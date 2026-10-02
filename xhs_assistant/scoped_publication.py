"""Explicit, single-note window-4 publication probe; never enabled by the GUI.

The caller supplies a reviewed immutable snapshot/account and a fresh evidence
directory. The normal fill adapters and offline network boundary stay unchanged.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from .browser_fill import FillError
from .library import now, rows, encode
from .publication import Publication, PublicationResult
from .review import Review
from .storage import write_json
from .integrations.window4 import Window4Adapter, BASE
from .integrations.publication_controls import PublicationControls


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class PublicationScope:
    snapshot_json: str
    account_json: str

    def __post_init__(self):
        account = self.account
        if account.get('sequence') != 4 or account.get('base_url') != BASE or account.get('simulation'):
            raise FillError('本次发布仅允许真实 4 号窗口。')
        if not all(account.get(k) for k in ('profile_id', 'account_id', 'account_name')):
            raise FillError('缺少已核对的账号信息。')
        if not self.snapshot.get('draft_id') or not self.snapshot.get('track_id'):
            raise FillError('缺少本次授权任务。')

    @property
    def snapshot(self): return json.loads(self.snapshot_json)

    @property
    def account(self): return json.loads(self.account_json)

    def check(self, track, key, account):
        if track != self.snapshot['track_id'] or key != self.snapshot['draft_id'] or account != self.account:
            raise FillError('任务或账号超出本次单篇发布授权范围。')


class ScopedPublication(Publication):
    def __init__(self, library, scope):
        super().__init__(library)
        self.scope = scope

    def prepare(self, track, key, account):
        self.scope.check(track, key, account)
        preview = Review(self.library).preview(track, key)
        if preview['errors'] or preview['snapshot'] != self.scope.snapshot:
            raise FillError('本次授权成稿已变化或图片不可用，未连接。')
        if not self.library.query('SELECT 1 FROM reviews WHERE draft_id=? AND valid=1', (key,)):
            raise FillError('本篇尚无有效成稿确认，未连接。')
        attempt = super().prepare(track, key, account)
        if {k:v for k,v in attempt['snapshot'].items() if k != 'account'} != self.scope.snapshot:
            self.update(attempt['id'], 'stale', '授权范围检查', '任务内容已变化，未连接。')
            raise FillError('任务内容已变化，未连接。')
        return attempt

    def run(self, attempt, adapter, stop, progress=lambda message: None):
        snapshot = attempt['snapshot']
        self.scope.check(snapshot['track_id'], snapshot['draft_id'], snapshot['account'])
        if ({k:v for k,v in snapshot.items() if k != 'account'} != self.scope.snapshot
                or getattr(adapter, 'scope', None) != self.scope):
            raise FillError('执行器或成稿超出本次授权范围，未连接。')
        return super().run(attempt, adapter, stop, progress)

    def resume_verified(self, attempt, adapter, stop, prior, verification, progress=lambda message: None):
        """Resume a stopped pre-submit attempt without uploading/filling again."""
        snapshot=attempt['snapshot'];key=snapshot['draft_id'];identity=attempt['id']
        self.scope.check(snapshot['track_id'], key, snapshot['account'])
        history=self.library.query('SELECT * FROM browser_fill_attempts WHERE id=?',(prior['id'],))
        if (getattr(adapter,'scope',None)!=self.scope or not history or
            history[0]['state']!='interrupted' or history[0]['stage']!='发布前页面核验' or
            json.loads(history[0]['snapshot'])!=snapshot or prior['snapshot']!=snapshot or
            not verification.get('verified') or verification.get('account_id')!=snapshot['account']['account_id'] or
            verification.get('product_id')!=snapshot['product']['external_id'] or not verification.get('spec')):
            self.update(identity,'failed','续接门禁','此前填写记录不符合安全续接条件。')
            raise FillError('此前填写记录不符合安全续接条件，未连接。')
        def claim(c):
            return c.execute("UPDATE browser_fill_attempts SET stage='连接账号' WHERE id=? AND state='running' AND stage='准备检查'",(identity,)).rowcount==1
        if not self.db.submit(claim).result():return '本次填写已启动或结束，未重复执行。'
        stage='连接账号'
        def update(state,stage,message='',evidence=None):self.update(identity,state,stage,message,evidence)
        def checkpoint(value):
            nonlocal stage
            stage=value
            if stop.is_set():raise FillError('已停止，未继续提交。')
            if not self.unchanged(snapshot):raise FillError('任务已变化，未提交。')
            update('running',stage);progress(stage)
        try:
            checkpoint('连接账号')
            with adapter.connect(snapshot['account']) as page:
                page.set_checkpoint(checkpoint)
                page.wrapped.selected_spec=verification['spec']
                page.wrapped.uploaded_files=self.files(snapshot)
                checkpoint('回读已有页面，不重复上传或填写')
                if not page.verify(snapshot).get('verified'):raise FillError('已有页面与授权成稿不一致，未提交。')
                return self.complete(page,attempt,checkpoint,update,stop)
        except Exception as exc:
            message=str(exc) if isinstance(exc,FillError) else '续接未完成，请检查现场和持久发布记录，未自动重试。'
            update('interrupted' if stop.is_set() else 'failed',stage,message)
            return message

    def reconcile_captured_receipt(self, attempt_id, success_page, responses, published):
        """Complete a conservative uncertain record from the same captured submit,
        corroborated by the creator's published tab. No browser call or new click.
        """
        result=classify_receipt(success_page.get('text',''),[],responses,success_page.get('url',''))
        try:
            impression=json.loads(published['attributes']['data-impression'])
            published_id=impression['noteTarget']['value']['noteId']
            published_tab=impression['index']['value']['channelTabName']
        except (KeyError,TypeError,ValueError):raise FillError('缺少已发布列表的笔记标识，保留待核实。')
        if (not result or result.state!='succeeded' or published_id!=result.note_id or published_tab!='published'
            or published.get('filter')!='已发布' or published.get('matches')!=1
            or published.get('title')!=self.scope.snapshot['copy']['title']):
            raise FillError('成功页、提交回执与已发布列表不一致，保留待核实。')
        def finish(c):
            c.execute('BEGIN IMMEDIATE')
            found=rows(c,'SELECT * FROM publication_records WHERE id=?',(attempt_id,))
            attempts=rows(c,'SELECT * FROM browser_fill_attempts WHERE id=?',(attempt_id,))
            if not found or not attempts:raise FillError('找不到本次发布记录。')
            record=found[0];attempt=attempts[0]
            expected={**self.scope.snapshot,'account':self.scope.account}
            if (record['draft_id']!=self.scope.snapshot['draft_id'] or json.loads(attempt['snapshot'])!=expected
                or attempt['state']=='running'):
                raise FillError('发布记录不属于本次已结束的授权任务。')
            previous=json.loads(record['evidence'])
            if record['state']=='succeeded' and previous.get('note_id')==result.note_id:return result
            if record['state']!='uncertain':raise FillError('发布状态已变化，未覆盖。')
            evidence={'phase':'captured_receipt_reconciled','state':'succeeded','note_id':result.note_id,
                      'url':result.url,'simulation':False,'previous':previous,'resolved_at':now(),
                      'success_page':'https://creator.xiaohongshu.com/publish/success',
                      'published_filter':'已发布','published_card':published.get('card_text',''),
                      'message':'同次提交返回成功与笔记 ID，成功页及已发布列表同 ID 核对通过；未重发。'}
            c.execute('UPDATE publication_records SET state=?,evidence=? WHERE id=?',('succeeded',encode(evidence),attempt_id))
            c.execute('DELETE FROM publication_queue WHERE draft_id=?',(record['draft_id'],))
            c.execute('UPDATE browser_fill_attempts SET stage=?,message=?,updated=? WHERE id=?',
                      ('发布结果：succeeded',evidence['message'],now(),attempt_id))
            self.log(c,record['draft_id'],'succeeded',evidence['message'])
            return result
        return self.db.submit(finish).result()


from .publication_receipt import classify_receipt


class ProbePage:
    def __init__(self, wrapped, scope, output, attempt_id, stop):
        self.wrapped = wrapped
        self.scope = scope
        self.output = Path(output)
        self.attempt_id = attempt_id
        self.stop = stop
        self.controls = None
        self.prepared = False
        self.started = time.monotonic()
        self.responses=[]
        wrapped.page.on('response', self.observe_response)

    def observe_response(self, response):
        # Observe the page's own submission; never send a second request or save credentials.
        if not self.controls or not self.controls.clicked: return
        url=urlsplit(response.url)
        if url.scheme!='https' or url.hostname!='edith.xiaohongshu.com' or url.path!='/web_api/sns/v2/note':return
        if response.request.method!='POST' or response.request.resource_type not in ('xhr','fetch'):return
        record={'at':now(),'origin':f'{url.scheme}://{url.netloc}','path':url.path,'http_status':response.status}
        try:
            from .operation_log import safe_text
            def project(value,depth=0):
                if not isinstance(value,dict) or depth>3:return {}
                result={}
                for key,item in value.items():
                    if key in ('code','success','msg','message','note_id','noteId','id','status') and isinstance(item,(str,int,float,bool)):
                        result[key]=safe_text(item)[:500] if isinstance(item,str) else item
                    elif key in ('data','result') and isinstance(item,dict):result[key]=project(item,depth+1)
                return result
            record['receipt_fields']=project(response.json())
        except Exception:record['body_readable']=False
        self.responses.append(record)
        try:
            with (self.output/'submit-responses.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps(record,ensure_ascii=False)+'\n')
        except Exception:pass

    def __getattr__(self, name): return getattr(self.wrapped, name)

    def verify(self, snapshot):
        result = self.wrapped.verify(snapshot)
        write_json(self.output/'verified-content.json', {'at':now(), **result})
        return result

    def capture(self, stage):
        p = self.wrapped.page
        evidence = {'at': now(), 'elapsed_seconds': round(time.monotonic()-self.started, 2),
                    'url': p.url, 'text': p.locator('body').inner_text(),
                    'buttons': p.get_by_role('button').all_text_contents(),
                    'links': p.locator('a[href]').evaluate_all('(nodes)=>nodes.map(n=>({text:n.innerText,href:n.href}))')}
        write_json(self.output / (stage+'.json'), evidence)
        p.screenshot(path=str(self.output / (stage+'.png')), full_page=True)
        return evidence

    def prepare_submit(self):
        if self.prepared:
            self.controls.prepare_submit()
            return
        self.capture('before-submit')
        expected = {'attempt_id': self.attempt_id, 'snapshot_sha256': digest(self.scope.snapshot), 'button_name': '发布',
                    'binding':'xhs-publish-btn/closed-shadow/button.ce-btn.bg-red'}
        write_json(self.output/'awaiting-submit-check.json', expected)
        # Operator inspects this very page's button before supplying its exact binding.
        deadline = time.monotonic()+600
        permit = self.output/'submit-check.json'
        while not permit.exists():
            self.wrapped.checkpoint('发布前页面核验')
            if time.monotonic() >= deadline: raise FillError('发布前页面核验超时，未提交。')
            self.wrapped.page.wait_for_timeout(200)
        if json.loads(permit.read_text('utf-8')) != expected:
            raise FillError('发布前核验与本次任务不匹配，未提交。')
        # Check task/page again after the bounded inspection pause.
        snapshot = {**self.scope.snapshot, 'account': self.scope.account}
        if not self.wrapped.verify(snapshot).get('verified'):
            raise FillError('提交前页面内容已变化，未提交。')
        from .integrations.shadow_publish_button import ShadowPublishButton
        button = ShadowPublishButton(self.wrapped.page)
        write_json(self.output/'submit-button.json',button.state())
        self.controls = PublicationControls(self.wrapped.page, button, self.read_result, timeout=60)
        self.controls.prepare_submit()
        self.prepared = True

    def read_result(self):
        p = self.wrapped.page
        return classify_receipt(p.locator('body').inner_text(), p.locator('a[href]').evaluate_all('(nodes)=>nodes.map(n=>n.href)'),self.responses,p.url)

    def submit(self):
        write_json(self.output/'click-intent.json', {'at':now(), 'attempt_id':self.attempt_id,
                                                    'snapshot_sha256':digest(self.scope.snapshot)})
        self.controls.submit()
        write_json(self.output/'click-returned.json', {'at':now(), 'attempt_id':self.attempt_id})

    def wait_result(self):
        try:
            return self.controls.wait_result()
        finally:
            self.capture('after-submit')


class ScopedWindow4Publisher(Window4Adapter):
    publication_enabled = True

    def __init__(self, scope, output, attempt_id, stop):
        self.scope, self.output, self.attempt_id, self.stop = scope, Path(output), attempt_id, stop

    @contextmanager
    def connect(self, account):
        self.scope.check(self.scope.snapshot['track_id'], self.scope.snapshot['draft_id'], account)
        with super().connect(account) as page:
            # Generic adapter picks first editor; require uniqueness for publishing.
            from .integrations.xhs_page import image_publish_page
            if len([p for p in page.page.context.pages if image_publish_page(p)]) != 1:
                raise FillError('4 号窗口存在多个图文发布页，未填写。')
            probe = ProbePage(page, self.scope, self.output, self.attempt_id, self.stop)
            try:
                yield probe
            finally:
                page.page.remove_listener('response',probe.observe_response)
                try: probe.capture('final-page')
                except Exception: pass  # Durable publication intent still records ambiguous results.
                if probe.controls:
                    try:probe.controls.button.close()
                    except Exception:pass
