"""Explicit offline injection for the same host protocol; never imports a browser."""
from copy import deepcopy
from .publication_contracts import CoreResult

SIMULATED_ACCOUNT = dict(base_url='http://127.0.0.1:54345',profile_id='local-simulation',
    sequence=1,identity_mode='window',account_id='',account_name='本地模拟',simulation=True)


class SimulatedPublisher:
    def __init__(self, account=None, scenario='normal'):
        self.expected_account = deepcopy(account or SIMULATED_ACCOUNT)
        self.scenario = scenario
        self.calls = 0

    def execute(self, fields, stop, notify, identity, *, fill_only=False):
        if not self.expected_account.get('simulation'):
            raise ValueError('模拟器不接受真实窗口。')
        self.calls += 1
        notify('填写合成任务')
        if self.scenario in ('upload_failed','publish_failed','window_error','login_required','unknown'):
            error = {'upload_failed':'upload_timeout','publish_failed':'publish_failed'}.get(self.scenario,self.scenario)
            return CoreResult({'status':'failed','error_type':error})
        if fill_only:return CoreResult({'status':'success'})
        notify('submit_intent')
        if self.scenario in ('uncertain','cancelled'):
            return CoreResult({'status':'failed','error_type':'timeout'},attempted=True)
        notify('success_page')
        if self.scenario=='post_failure':
            return CoreResult({'status':'failed','error_type':'unknown'},True,True)
        return CoreResult({'status':'success'},True,True)

    def close(self):
        pass


def plan_account(sequence):
    return {**SIMULATED_ACCOUNT,'sequence':sequence,'profile_id':f'local-plan-{sequence}'}
