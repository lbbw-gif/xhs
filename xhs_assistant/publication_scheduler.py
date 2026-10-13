"""Serial, durable plan execution; browser work is injected and never implicit."""
import json
import random
from datetime import datetime, timezone
from threading import Event

from .library import now, rows
from .publication_plans import PublicationPlans, _settle
from .workbench_publication import WorkbenchPublication
from .publication_contracts import content_snapshot
from .publication_cooldown import remaining, sync_plan


class PublicationScheduler:
    def __init__(self, library, track, plan_id, accounts, adapter_factory=None, *, clock=None, draw=None, progress=None,
                 offline_core_factory=None):
        self.library=library;self.db=library.db;self.plans=PublicationPlans(library)
        self.track=track;self.plan_id=plan_id
        self.accounts={seq:dict(account) for seq,account in accounts.items()}
        self.batch=None
        if adapter_factory is None:
            from .caopanshou_publication import CaopanshouBatch
            self.batch=CaopanshouBatch(self.accounts,library.root,offline_core_factory=offline_core_factory)
            self.adapter_factory=lambda attempt:self.batch.publisher(attempt['snapshot']['account'])
        else:
            if offline_core_factory is not None:raise ValueError('不可同时指定两种执行工厂')
            self.adapter_factory=adapter_factory
        self.clock=clock or (lambda:datetime.now(timezone.utc));self.draw=draw or random.randint
        self.progress=progress or (lambda message:None)
        self.wake=Event();self.end_requested=False;self.adapters={};self.system_pause=False

    def request_pause(self):self.wake.set()

    def request_end(self):self.end_requested=True;self.wake.set()

    def start(self, revision):
        def write(c):
            c.execute('BEGIN IMMEDIATE')
            p=self.plans._plan(c,self.track,self.plan_id,revision)
            if p['state'] not in ('ready','paused'):raise ValueError('计划不是待开始或暂停状态。')
            for (raw,) in c.execute("SELECT snapshot FROM publication_plan_items WHERE plan_id=? AND state='queued'", (self.plan_id,)):
                if 'publication_options' not in json.loads(raw):
                    raise ValueError('旧计划未冻结绑定商品选项，请重新预览保存；已开始的旧计划请结束后重新安排剩余项。')
            if c.execute("SELECT 1 FROM publication_plan_items i JOIN publication_records r ON r.id=i.attempt_id WHERE i.plan_id=? AND r.state='uncertain'",(self.plan_id,)).fetchone():
                raise ValueError('计划中有待人工核实的发布结果，请先登记核实结论。')
            if c.execute('SELECT 1 FROM publication_execution_owner').fetchone() or c.execute("SELECT 1 FROM browser_fill_attempts WHERE state='running'").fetchone():
                raise ValueError('已有发布操作执行中，请等待结束。')
            windows=rows(c,"SELECT w.* FROM publication_plan_windows w WHERE plan_id=? AND EXISTS (SELECT 1 FROM publication_plan_items i WHERE i.plan_id=w.plan_id AND i.sequence=w.sequence AND i.state='queued')",(self.plan_id,))
            if not windows:raise ValueError('计划没有剩余待执行项。')
            profiles=set()
            for w in windows:
                seq=w['sequence'];a=self.accounts.get(seq,{})
                self.plans._window(c,self.track,seq)
                if (a.get('sequence')!=seq or a.get('identity_mode')!='window' or not a.get('profile_id')
                        or bool(a.get('simulation'))!=bool(p['simulation']) or a.get('base_url')!='http://127.0.0.1:54345'):
                    raise ValueError(f'{seq} 号窗口尚未核对或模式不匹配。')
                if a['profile_id'] in profiles:raise ValueError('多个窗口指向同一环境，未开始。')
                profiles.add(a['profile_id'])
                if w['profile_id'] and w['profile_id']!=a['profile_id']:raise ValueError('窗口环境 ID 已变化，不能更换原目标。')
                c.execute("UPDATE publication_plan_windows SET profile_id=?,held_reason='' WHERE plan_id=? AND sequence=?",(a['profile_id'],self.plan_id,seq))
            c.execute('INSERT INTO publication_execution_owner VALUES (1,?)',(self.plan_id,))
            c.execute("UPDATE publication_plans SET state='running',started=1,revision=revision+1,updated=? WHERE id=?",(now(),self.plan_id))
        self.db.submit(write).result()

    def _owned(self,c):
        p=self.plans._plan(c,self.track,self.plan_id)
        owner=c.execute('SELECT plan_id FROM publication_execution_owner').fetchone()
        if p['state']!='running' or not owner or owner[0]!=self.plan_id:raise ValueError('计划已失去执行占用，已停止。')
        return p

    def next_item(self):
        """Claim and link the attempt in one transaction; returns a wait or attempt."""
        def write(c):
            c.execute('BEGIN IMMEDIATE');p=self._owned(c)
            if c.execute("SELECT 1 FROM publication_plan_items WHERE plan_id=? AND state='running'",(self.plan_id,)).fetchone():
                raise ValueError('上一项尚未结束，不可再次领取。')
            windows=rows(c,'SELECT * FROM publication_plan_windows WHERE plan_id=? ORDER BY position',(self.plan_id,))
            pending=False;delays=[]
            for offset in range(len(windows)):
                index=(p['cursor']+offset)%len(windows);w=windows[index]
                items=rows(c,"SELECT * FROM publication_plan_items WHERE plan_id=? AND sequence=? AND state='queued' ORDER BY position,id LIMIT 1",(self.plan_id,w['sequence']))
                if not items:continue
                pending=True
                if w['held_reason']:continue
                due=datetime.fromisoformat(w['next_due']) if w['next_due'] else self.clock()
                delay=max((due-self.clock()).total_seconds(),
                          remaining(c,self.accounts[w['sequence']],self.clock()))
                if delay>0:delays.append(delay);continue
                try:self.plans._window(c,self.track,w['sequence'])
                except ValueError as exc:
                    c.execute('UPDATE publication_plan_windows SET held_reason=? WHERE plan_id=? AND sequence=?',(str(exc),self.plan_id,w['sequence']));continue
                item=items[0]
                c.execute('SAVEPOINT prepare_item')
                try:
                    if self.plans._snapshot(c,self.track,item['draft_id'],self.plan_id)!=content_snapshot(json.loads(item['snapshot'])):raise ValueError('计划保存后成稿已变化。')
                    attempt=WorkbenchPublication(self.library,clock=self.clock,draw=self.draw)._prepare(c,self.track,item['draft_id'],self.accounts[w['sequence']],plan_item_id=item['id'])
                except ValueError as exc:
                    c.execute('ROLLBACK TO prepare_item');c.execute('RELEASE prepare_item')
                    c.execute("UPDATE publication_plan_items SET state='stale',message=? WHERE id=?",(str(exc),item['id']))
                    c.execute('UPDATE publication_plans SET cursor=?,revision=revision+1,updated=? WHERE id=?',((index+1)%len(windows),now(),self.plan_id))
                    return dict(kind='skip',message=str(exc))
                c.execute('RELEASE prepare_item')
                c.execute("UPDATE publication_plan_items SET state='running',attempt_id=? WHERE id=?",(attempt['id'],item['id']))
                c.execute('UPDATE publication_plans SET cursor=?,revision=revision+1,updated=? WHERE id=?',((index+1)%len(windows),now(),self.plan_id))
                return dict(kind='attempt',attempt=attempt,item=item)
            if delays:return dict(kind='wait',seconds=min(delays))
            if pending:return dict(kind='held')
            return dict(kind='done')
        return self.db.submit(write).result()

    def finish_attempt(self,item):
        def write(c):
            c.execute('BEGIN IMMEDIATE');p=self._owned(c)
            current=rows(c,'SELECT * FROM publication_plan_items WHERE id=? AND plan_id=?',(item['id'],self.plan_id))[0]
            if current['state']!='running':return 'already_finished'
            attempt=rows(c,'SELECT * FROM browser_fill_attempts WHERE id=?',(current['attempt_id'],))[0]
            if attempt['state']=='running':raise ValueError('发布尝试尚未结束，不能推进。')
            record=c.execute('SELECT state,evidence FROM publication_records WHERE id=?',(attempt['id'],)).fetchone()
            evidence=json.loads(attempt['evidence']);scope=evidence.get('failure_scope','system')
            if record:
                state=record[0]
                # Receipt persistence failure leaves submit intent, and pauses the plan.
                receipt=json.loads(record[1])
                scope=receipt.get('failure_scope','item') if receipt.get('phase') in ('receipt','manual_resolution') else 'system'
                if state=='uncertain':scope='system'
            else:state='stale' if attempt['state']=='stale' else 'failed'
            c.execute('UPDATE publication_plan_items SET state=?,message=? WHERE id=?',(state,attempt['message'],item['id']))
            sync_plan(c, attempt['id'])
            if scope=='window':c.execute('UPDATE publication_plan_windows SET held_reason=? WHERE plan_id=? AND sequence=?',(attempt['message'] or '窗口检查失败，请重新核对。',self.plan_id,item['sequence']))
            c.execute('UPDATE publication_plans SET revision=revision+1,updated=? WHERE id=?',(now(),self.plan_id))
            return scope
        return self.db.submit(write).result()

    def pause(self):
        def write(c):
            _settle(c,self.plan_id)
            if self.system_pause:
                c.execute("UPDATE publication_plans SET state='paused' WHERE id=? AND state!='cancelled'",(self.plan_id,))
        self.db.submit(write).result()

    def run(self):
        """Only called after explicit start; pause/end never interrupts a submit."""
        try:
            while not self.wake.is_set():
                result=self.next_item();kind=result['kind']
                if kind in ('done','held'):
                    self.progress('所有剩余窗口已挂起，请重新核对。' if kind=='held' else '本批执行结束。');break
                if kind=='wait':
                    self.progress(f"等待同窗间隔，最近约 {int(result['seconds'])+1} 秒后可执行。")
                    self.wake.wait(min(result['seconds'],1));continue
                if kind=='skip':self.progress('跳过失效成稿：'+result['message']);continue
                item=result['item'];attempt=result['attempt']
                self.progress(f"{item['sequence']} 号窗口 · 第 {item['position']+1} 篇")
                seq=item['sequence']
                if seq not in self.adapters:self.adapters[seq]=self.adapter_factory(attempt)
                adapter=self.adapters[seq]
                if hasattr(adapter,'set_window_completion'):
                    others=self.library.query("SELECT state FROM publication_plan_items WHERE plan_id=? AND sequence=? AND id!=?",(self.plan_id,seq,item['id']))
                    adapter.set_window_completion(all(row['state']=='succeeded' for row in others))
                WorkbenchPublication(self.library,clock=self.clock,draw=self.draw).run(attempt,adapter,Event(),self.progress)
                if self.finish_attempt(item)=='system':
                    self.system_pause=True
                    self.progress('未分类故障或结果保存异常，计划暂停，请查看执行记录。');break
        except Exception:
            self.system_pause=True
            # Never leave a runnable attempt which could be retried after an exception.
            def interrupted(c):
                c.execute("UPDATE browser_fill_attempts SET state='interrupted',message='计划异常停止，请查看执行记录。',updated=? WHERE state='running' AND id IN (SELECT attempt_id FROM publication_plan_items WHERE plan_id=?)",(now(),self.plan_id))
            self.db.submit(interrupted).result()
            raise
        finally:
            for adapter in self.adapters.values():
                adapter.close()
            self.adapters.clear()
            if self.batch:self.batch.close()
            self.pause()
            if self.end_requested:
                p=self.plans.get(self.track,self.plan_id)
                if p['state'] not in ('completed','cancelled'):self.plans.cancel(self.track,self.plan_id,p['revision'])
