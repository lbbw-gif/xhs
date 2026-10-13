"""Local publication service: immutable snapshots, durable submit intent and local results."""
import json
from copy import deepcopy
from dataclasses import dataclass
from .publication_state import PublicationState, FillError
from .library import encode, now, rows
from .operation_log import safe_text
from .publication_contracts import CORE_VERSION, CoreResult, content_snapshot
from .caopanshou_publication import task_fields


@dataclass(frozen=True)
class PublicationResult:
    state: str
    message: str = ''


class Publication(PublicationState):
    def pending(self, track):
        return self.library.query("""SELECT r.*, cd.title, p.name AS product_name, a.snapshot AS attempt_snapshot
            FROM publication_records r JOIN drafts d ON d.id=r.draft_id
            JOIN products p ON p.id=d.product_id LEFT JOIN copy_drafts cd ON cd.draft_id=d.id
            LEFT JOIN browser_fill_attempts a ON a.id=r.id
            WHERE d.track_id=? AND r.state='uncertain' ORDER BY r.created,r.id""", (track,))

    def resolve(self, track, record_id, expected_evidence, decision, basis):
        if decision not in ('succeeded','failed'):raise ValueError('请选择已发布或确认未发布。')
        basis=basis.strip()
        if not basis:raise ValueError('请填写人工核实依据。')
        def write(c):
            c.execute('BEGIN IMMEDIATE')
            found=rows(c,"""SELECT r.* FROM publication_records r JOIN drafts d ON d.id=r.draft_id
                WHERE r.id=? AND d.track_id=?""",(record_id,track))
            if not found:raise ValueError('发布记录不存在或不属于当前赛道。')
            record=found[0];key=record['draft_id']
            if record['state']!='uncertain' or record['evidence']!=expected_evidence:
                raise ValueError('记录已变化，请刷新后重新核对。')
            if c.execute("SELECT 1 FROM browser_fill_attempts WHERE draft_id=? AND state='running'",(key,)).fetchone():
                raise ValueError('此任务仍在运行，请结束后再核实。')
            previous=json.loads(record['evidence'])
            evidence={'phase':'manual_resolution','previous':previous,
                'simulation':bool(previous.get('simulation')), 'state':decision,
                'basis':safe_text(basis),'resolved_at':now()}
            c.execute('UPDATE publication_records SET state=?,evidence=? WHERE id=?',(decision,encode(evidence),record_id))
            if decision=='succeeded':c.execute('DELETE FROM publication_queue WHERE draft_id=?',(key,))
            self.log(c,key,'人工核实：'+('已发布' if decision=='succeeded' else '确认未发布'),basis)
            from .publication_plans import _settle
            for (plan_id,) in c.execute('SELECT plan_id FROM publication_plan_items WHERE attempt_id=?',(record_id,)).fetchall():
                _settle(c,plan_id,keep_running=True)
        self.db.submit(write).result()

    @staticmethod
    def log(c, key, stage, message):
        c.execute('INSERT INTO operation_events(created,source,task_id,level,stage,message) VALUES (?,?,?,?,?,?)',
                  (now(), '发布', key, '提醒' if stage in ('uncertain','待核实') else '信息', stage, safe_text(message)))

    def run(self, attempt, adapter, stop, progress=lambda message:None, *, fill_only=False):
        snapshot = deepcopy(attempt['snapshot'])
        identity = attempt['id']
        key = snapshot['draft_id']
        state = dict(intent=False, attempted=False, success_page=False, post_warning=False, stage='准备检查')
        def claim(c):
            from .publication_cooldown import require_available
            row = c.execute('SELECT snapshot FROM browser_fill_attempts WHERE id=?', (identity,)).fetchone()
            if not row or json.loads(row[0]) != snapshot:
                raise FillError('本地任务快照不一致，未执行。')
            if not c.execute("SELECT 1 FROM browser_fill_attempts WHERE id=? AND state='running' AND stage='准备检查'", (identity,)).fetchone():
                return False
            require_available(c, snapshot['account'], self.clock())
            return c.execute("UPDATE browser_fill_attempts SET stage='连接窗口' WHERE id=? AND state='running' AND stage='准备检查'", (identity,)).rowcount == 1
        try:
            claimed = self.db.submit(claim).result()
        except FillError:
            self.db.submit(lambda c: c.execute("""UPDATE browser_fill_attempts
                SET state='failed',stage='本地检查未通过',message=?,updated=?
                WHERE id=? AND state='running' AND stage='准备检查'""",
                ('同窗间隔或任务快照已变化，未连接浏览器。',now(),identity))).result()
            raise
        if not claimed:
            return '本次执行已启动或结束，未重复执行。'
        def event(stage):
            state['stage'] = stage
            if stage == 'success_page':state['success_page'] = True
            if stage == 'post_publish_warning':state['post_warning'] = True
            if stage == 'submit_intent':
                if fill_only:raise FillError('仅填写验证模式禁止提交。')
                if state['intent']:raise FillError('本篇已尝试提交，禁止再次提交。')
                if stop.is_set():raise FillError('提交前已停止。')
                self.files(snapshot)
                def intent(c):
                    c.execute('BEGIN IMMEDIATE')
                    if self._current(c,snapshot['track_id'],key) != content_snapshot(snapshot):
                        raise FillError('成稿已变化，未提交。')
                    c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                        (identity,key,'uncertain',encode(dict(phase='submit_intent',core_version=CORE_VERSION,
                        simulation=bool(snapshot['account'].get('simulation')))),now()))
                    self.log(c,key,'待核实','已持久化提交意图，尚未取得成功结果。')
                    from .publication_cooldown import persist
                    persist(c, identity, snapshot['account'], self.clock())
                self.db.submit(intent).result()
                state['intent'] = True
                state['attempted'] = True
            elif not state['intent']:
                if stop.is_set():raise FillError('已停止当前操作。')
                if not self.unchanged(snapshot):raise FillError('任务内容已变化，已停止。')
            self.update(identity,'running',stage,evidence=state)
            progress(stage)
        try:
            if adapter.expected_account != snapshot['account']:
                raise FillError('执行器与所选窗口不一致，未连接。')
            event('准备窗口')
            fields = task_fields(snapshot,self.files(snapshot))
            result = adapter.execute(fields,stop,event,identity,fill_only=fill_only)
            if not isinstance(result,CoreResult):raise RuntimeError('核心结果无法识别')
        except Exception as exc:
            result = CoreResult({'status':'failed','error_type':'cancelled' if stop.is_set() else 'unknown',
                                 'error':safe_text(str(exc))})
        result.attempted |= state['attempted']
        result.success_page |= state['success_page']
        result.post_warning |= state['post_warning']
        success = result.raw.get('status') == 'success'
        error_type = result.raw.get('error_type','unknown')
        scope = 'window' if error_type in ('window_error','login_required') else 'system' if error_type in ('unknown','evidence_missing') else 'item'
        if result.success_page:
            final = 'succeeded'
            if not success or result.post_warning:scope = 'system'
            else:scope = 'item'
        elif result.attempted or state['intent']:
            final = 'uncertain'
            scope = 'system'
        elif fill_only and success:
            final = 'filled'
            scope = 'item'
        else:
            final = 'failed'
            # A bare success without success-page evidence is an invalid core result.
            if success:scope = 'system'
        evidence = {**result.evidence(), 'phase':'receipt', 'state':final,'failure_scope':scope,
                    'simulation':bool(snapshot['account'].get('simulation'))}
        message = {'succeeded':'发布成功，已保存本地记录。','uncertain':'发布结果待人工确认，禁止自动重发。',
                   'failed':'发布未完成，任务保留。','filled':'仅填写验证完成，未发布。'}[final]
        if final=='succeeded' and scope=='system':message += ' 发布后操作异常，计划暂停，请检查。'
        if result.raw.get('cleanup_warnings'):
            message += ' 浏览器连接或窗口收尾未完整完成，请查看日志。'
        if result.raw.get('error'):message += ' ' + safe_text(str(result.raw['error']))
        evidence['publication_options'] = deepcopy(snapshot.get('publication_options', {}))
        evidence['message'] = message
        def finish(c):
            c.execute('BEGIN IMMEDIATE')
            if not fill_only:
                from .publication_cooldown import persist
                persist(c, identity, snapshot['account'], self.clock())
            if final != 'filled':
                if state['intent']:
                    changed = c.execute("UPDATE publication_records SET state=?,evidence=? WHERE id=? AND state='uncertain'", (final,encode(evidence),identity)).rowcount
                    if changed != 1:raise FillError('发布记录已变化，请核实。')
                else:
                    c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)', (identity,key,final,encode(evidence),now()))
                if final=='succeeded':c.execute('DELETE FROM publication_queue WHERE draft_id=?',(key,))
            c.execute("UPDATE browser_fill_attempts SET state=?,stage=?,message=?,evidence=?,updated=? WHERE id=? AND state='running'",
                ('filled' if final in ('succeeded','uncertain','filled') else 'failed','发布结果：'+final,message,encode(evidence),now(),identity))
            self.log(c,key,final,message)
        try:
            self.db.submit(finish).result()
        except Exception:
            # Commit failure never becomes retryable success/failure. Intent remains.
            self.update(identity,'interrupted','结果保存异常','结果保存失败，请人工核实；未自动重试。',
                        {**evidence,'failure_scope':'system'})
            raise
        return ('【本地模拟】' if snapshot['account'].get('simulation') else '') + message
