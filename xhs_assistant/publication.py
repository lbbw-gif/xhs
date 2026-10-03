"""Single-pass filling and publication with a durable, no-retry submit boundary."""
import json
from dataclasses import dataclass
from .browser_fill import BrowserFill, FillError
from .library import encode, now, rows
from .operation_log import safe_text


@dataclass(frozen=True)
class PublicationResult:
    state: str
    note_id: str = ''
    url: str = ''
    message: str = ''


class Publication(BrowserFill):
    def pending(self, track):
        return self.library.query("""SELECT r.*, cd.title, p.name AS product_name, a.snapshot AS attempt_snapshot
            FROM publication_records r JOIN drafts d ON d.id=r.draft_id
            JOIN products p ON p.id=d.product_id LEFT JOIN copy_drafts cd ON cd.draft_id=d.id
            LEFT JOIN browser_fill_attempts a ON a.id=r.id
            WHERE d.track_id=? AND r.state='uncertain' ORDER BY r.created,r.id""", (track,))

    def resolve(self, track, record_id, expected_evidence, decision, basis, note_id=''):
        if decision not in ('succeeded','failed'):raise ValueError('请选择已发布或确认未发布。')
        basis=basis.strip();note_id=note_id.strip()
        if not basis:raise ValueError('请填写人工核实依据。')
        if decision=='succeeded' and not note_id:raise ValueError('确认已发布时必须填写笔记 ID。')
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
                'simulation':bool(previous.get('simulation')), 'state':decision, 'note_id':note_id,
                'basis':safe_text(basis),'resolved_at':now()}
            c.execute('UPDATE publication_records SET state=?,evidence=? WHERE id=?',(decision,encode(evidence),record_id))
            if decision=='succeeded':c.execute('DELETE FROM publication_queue WHERE draft_id=?',(key,))
            self.log(c,key,'人工核实：'+('已发布' if decision=='succeeded' else '确认未发布'),basis)
            from .publication_plans import _settle
            for (plan_id,) in c.execute('SELECT plan_id FROM publication_plan_items WHERE attempt_id=?',(record_id,)).fetchall():
                _settle(c,plan_id,keep_running=True)
        self.db.submit(write).result()

    def prepare(self, track, key, account):
        if self.library.query("SELECT 1 FROM publication_records WHERE draft_id=? AND state='succeeded'", (key,)):
            raise FillError('此任务已经发布，不重复提交。')
        return super().prepare(track, key, account)

    def run(self, attempt, adapter, stop, progress=lambda message: None):
        # Window4Adapter deliberately has no capability until real receipt UI is validated.
        if getattr(adapter, 'publication_enabled', False) is not True:
            self.update(attempt['id'], 'failed', '发布门禁', '适配器尚未接入发布回执，未连接。')
            raise FillError('此适配器尚未接入发布与回执验证，未连接浏览器。')
        return super().run(attempt, adapter, stop, progress)

    def complete(self, page, attempt, checkpoint, update, stop):
        identity = attempt['id']; snapshot = attempt['snapshot']; key = snapshot['draft_id']
        checkpoint('提交前核对')
        self.files(snapshot)
        page.prepare_submit()
        checkpoint('记录提交意图')

        def intent(c):
            c.execute('BEGIN IMMEDIATE')
            if not self.unchanged_in_transaction(c, snapshot):
                raise FillError('任务内容已变化，未提交。')
            if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state IN ('succeeded','uncertain')", (key,)).fetchone():
                raise FillError('任务已发布或待核实，未重复提交。')
            c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                      (identity, key, 'uncertain', encode({'phase': 'submit_intent', 'simulation': bool(snapshot['account'].get('simulation'))}), now()))
            self.log(c, key, '待核实', '已记录提交意图；尚未取得发布结果。')
        self.db.submit(intent).result()
        # Once a click is attempted, a transport exception cannot prove no submission.
        # Do not run fill checkpoints: the durable uncertain record intentionally blocks new fills.
        failure_scope='item'
        try:
            if stop.is_set():
                result = PublicationResult('failed', message='提交前已停止，未点击发布。')
            else:
                page.submit()
                result = page.wait_result()
        except Exception as exc:
            failure_scope=getattr(exc,'failure_scope','system')
            result = PublicationResult('uncertain', message='提交后未取得明确结果，请核实；未自动重试。')
        if not isinstance(result, PublicationResult) or result.state not in ('succeeded', 'failed', 'uncertain'):
            result = PublicationResult('uncertain', message='发布回执无法识别，请核实；未自动重试。')
        if result.state == 'succeeded' and not result.note_id.strip():
            result = PublicationResult('uncertain', message='缺少可核对的笔记标识，请核实。')
        evidence = dict(phase='receipt', state=result.state, note_id=result.note_id, url=result.url,failure_scope=failure_scope,
                        message=safe_text(result.message), simulation=bool(snapshot['account'].get('simulation')))
        def finish(c):
            c.execute('BEGIN IMMEDIATE')
            changed = c.execute("UPDATE publication_records SET state=?,evidence=? WHERE id=? AND state='uncertain'",
                                (result.state, encode(evidence), identity)).rowcount
            if changed != 1:
                raise FillError('发布记录状态已变化，请核实。')
            if result.state == 'succeeded':
                c.execute('DELETE FROM publication_queue WHERE draft_id=?', (key,))
            self.log(c, key, result.state, result.message)
        try:
            self.db.submit(finish).result()
        except Exception:
            # Intent survives even if success receipt persistence fails; never click again.
            update('filled', '发布结果待核实', '发布结果保存未完成，请核实；未自动重试。')
            return '发布结果保存未完成，请核实；未自动重试。'
        prefix = '【本地模拟】' if snapshot['account'].get('simulation') else ''
        message = {'succeeded': '发布成功，已更新任务状态。', 'failed': '发布未完成，任务保留。',
                   'uncertain': '发布结果待核实，禁止自动重发。'}[result.state]
        if result.message:
            message += ' ' + safe_text(result.message)
        update('filled', '发布结果：' + result.state, message)
        return prefix + message

    def unchanged_in_transaction(self, c, snapshot):
        return self._current(c, snapshot['track_id'], snapshot['draft_id']) == {
            k: v for k, v in snapshot.items() if k != 'account'}

    @staticmethod
    def log(c, key, stage, message):
        c.execute('INSERT INTO operation_events(created,source,task_id,level,stage,message) VALUES (?,?,?,?,?,?)',
                  (now(), '发布', key, '提醒' if stage in ('uncertain','待核实') else '信息', stage, safe_text(message)))
