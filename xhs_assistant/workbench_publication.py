"""Normal single-note publication: current approved draft and selected account."""
import json
from .browser_fill import FillError
from .publication import Publication


class WorkbenchPublication(Publication):
    @staticmethod
    def same_target(left, right):
        if right.get('identity_mode') == 'window':
            return all(left.get(k) == right.get(k) for k in ('base_url','profile_id','sequence','simulation'))
        return left == right

    @classmethod
    def same_snapshot(cls, left, right):
        return (cls.same_target(left['account'],right['account']) and
                {k:v for k,v in left.items() if k!='account'} == {k:v for k,v in right.items() if k!='account'})

    def resume_source(self, track, key, account):
        attempts = self.history(track, key)
        if not attempts:
            raise FillError('没有可继续的填写记录。')
        previous = attempts[0]
        snapshot = json.loads(previous['snapshot'])
        if (previous['state'] not in ('failed', 'interrupted') or '话题' not in previous['stage']
            or not self.same_target(snapshot['account'], account) or not self.unchanged(snapshot)
            or self.library.query('SELECT 1 FROM publication_records WHERE draft_id=?', (key,))):
            raise FillError('仅可继续同一窗口、同一成稿在话题阶段停止且从未提交的笔记。')
        return previous

    def prepare_resume(self, track, key, account):
        previous = self.resume_source(track, key, account)
        attempt = self.prepare(track, key, account)
        attempt['resume_source'] = previous['id']
        return attempt

    def fill_page(self, page, attempt, status, checkpoint):
        if not attempt.get('resume_source'):
            return super().fill_page(page, attempt, status, checkpoint)
        snapshot = attempt['snapshot']
        previous = self.library.query('SELECT * FROM browser_fill_attempts WHERE id=?', (attempt['resume_source'],))
        if (not previous or previous[0]['state'] not in ('failed', 'interrupted')
            or '话题' not in previous[0]['stage'] or not self.same_snapshot(json.loads(previous[0]['snapshot']), snapshot)
            or self.library.query('SELECT 1 FROM publication_records WHERE draft_id=?', (snapshot['draft_id'],))):
            raise FillError('原填写记录已变化或存在提交记录，未继续。')
        if status.get('empty'):
            raise FillError('原未提交页面已不存在，未重新上传。')
        checkpoint('核对未提交图文及已完成话题')
        page.resume_topics(snapshot, self.files(snapshot))
        checkpoint('挂载商品'); page.attach_product(dict(snapshot['product']))

    def _current(self, c, track, key):
        snapshot=super()._current(c,track,key)
        approved=c.execute('SELECT snapshot FROM reviews WHERE draft_id=? AND valid=1',(key,)).fetchone()
        if not approved or json.loads(approved[0])!=snapshot:
            raise FillError('请先完成当前图文的成稿确认，再发布。')
        return snapshot

    def prepare(self,track,key,account):
        if account.get('identity_mode') == 'window':
            account={**account,'account_id':'','account_name':''}
        if not account.get('simulation') and account.get('sequence') not in self.library.track_browser_sequences(track):
            raise FillError('发布窗口不属于当前赛道，请重新连接。')
        return super().prepare(track,key,account)

    def unchanged(self,snapshot):
        account=snapshot['account']
        if not account.get('simulation') and account.get('sequence') not in self.library.track_browser_sequences(snapshot['track_id']):
            return False
        return super().unchanged(snapshot)

    def run(self,attempt,adapter,stop,progress=lambda message:None):
        if getattr(adapter,'expected_account',None)!=attempt['snapshot']['account']:
            self.update(attempt['id'],'failed','账号核对','发布执行器与所选账号不一致，未连接。')
            raise FillError('发布执行器与所选账号不一致，未连接。')
        return super().run(attempt,adapter,stop,progress)
