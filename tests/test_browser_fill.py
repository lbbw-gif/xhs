from contextlib import contextmanager
from threading import Event
import json

import pytest

from test_image_processing import scene, submit, success_runner
from xhs_assistant.browser_fill import BrowserFill, BrowserSettings, FillError
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.integrations.bitbrowser import BitBrowser

ACCOUNT = dict(base_url='http://127.0.0.1:54345', profile_id='fixed-id', sequence=1,
               account_id='account-1', account_name='测试账号')


class FakePage:
    def __init__(self):
        self.calls = []; self.status = dict(account_id='account-1', empty=True, ready=True)
    @contextmanager
    def connect(self, account):
        assert account == ACCOUNT
        yield self
    def inspect(self): return self.status
    def upload(self, files): self.calls.append(('images', files))
    def fill_copy(self, text): self.calls.append(('copy', text))
    def attach_product(self, product): self.calls.append(('product', product))
    def verify(self, snapshot): return {'verified': True, 'product_id': snapshot['product']['external_id']}


def ready(scene):
    _, lib, _, processor, track, key, settings = scene
    jobs = submit(scene); processor.run(jobs, settings, runner=success_runner)
    PublicationPlan(lib).add(track, [key])
    service = BrowserFill(lib)
    return service, service.prepare(track, key, ACCOUNT)


def test_fill_has_no_publication_or_approval_and_saves_snapshot(scene):
    service, attempt = ready(scene); _,lib,_,_,t,k,_ = scene
    page = FakePage()
    with pytest.raises(FillError, match='正在填写'): service.prepare(t,k,ACCOUNT)
    assert '待浏览器检查' in service.run(attempt,page,Event())
    assert [a[0] for a in page.calls] == ['images','copy','product']
    assert page.calls[0][1][0]['name'] == '01.png'
    assert page.calls[1][1] == attempt['snapshot']['copy']
    assert service.history(t,k)[0]['state'] == 'filled'
    assert lib.query('SELECT * FROM publication_records') == []
    assert lib.query('SELECT * FROM reviews') == []
    assert lib.query('SELECT * FROM publication_queue')
    page.calls.clear()
    assert '未重复执行' in service.run(attempt,page,Event()) and not page.calls


@pytest.mark.parametrize('status,message', [({'account_id':'other'},'账号'),({'empty':False},'已有'),({'ready':False},'页面')])
def test_preflight_never_writes_wrong_account_or_existing_content(scene,status,message):
    service,attempt=ready(scene);page=FakePage();page.status.update(status)
    assert message in service.run(attempt,page,Event())
    assert not page.calls


def test_mid_fill_edit_stops_and_retains_original_snapshot(scene):
    service,attempt=ready(scene);_,lib,_,_,t,k,_=scene;page=FakePage()
    def edit(files):
        page.calls.append(('images',files))
        Copywriting(lib).save(t,k,attempt['snapshot']['copy_revision'],{'title':'手动新标题'})
    page.upload=edit
    assert '已变化' in service.run(attempt,page,Event())
    assert len(page.calls)==1
    result=service.history(t,k)[0]
    assert result['state']=='stale'
    assert json.loads(result['snapshot'])['copy']['title']!='手动新标题'


def test_raw_browser_errors_are_not_saved_and_no_retry(scene):
    service,attempt=ready(scene);page=FakePage()
    def fail(files): page.calls.append('upload');raise RuntimeError('Cookie: secret-token')
    page.upload=fail
    message=service.run(attempt,page,Event())
    assert 'secret' not in message and '未自动重试' in message
    assert page.calls==['upload']


def test_product_diagnostics_persist_on_failure(scene):
    service,attempt=ready(scene);page=FakePage()
    page.product_diagnostics=[{'target':'exact-id','ids':[['exact-id'],['old-id']],'count':2}]
    def fail(product): raise FillError('商品搜索结果已变化')
    page.attach_product=fail
    assert '商品搜索结果已变化' in service.run(attempt,page,Event())
    row=service.history(attempt['snapshot']['track_id'],attempt['snapshot']['draft_id'])[0]
    assert json.loads(row['evidence'])['product_search']==page.product_diagnostics


def test_stop_and_file_corruption_before_upload(scene):
    service,attempt=ready(scene);page=FakePage();stop=Event();stop.set()
    assert '停止' in service.run(attempt,page,stop) and not page.calls
    snapshot=attempt['snapshot'];path=service.library.root/snapshot['images'][0]['path']
    path.write_bytes(b'broken')
    with pytest.raises(FillError,match='图片'):service.prepare(snapshot['track_id'],snapshot['draft_id'],ACCOUNT)


def test_corrupt_last_file_blocks_whole_group_before_upload(scene):
    service, attempt = ready(scene)
    snapshot = attempt['snapshot']
    snapshot['images'].append({**snapshot['images'][0], 'sha256': 'invalid'})
    page = FakePage()
    # Model an unchanged two-image snapshot whose final file fails validation.
    service.unchanged = lambda _: True
    assert '第 2 张图片' in service.run(attempt, page, Event())
    assert not page.calls


def test_reopen_marks_inflight_interrupted_and_backup_keeps_history(scene,tmp_path):
    service,attempt=ready(scene);runtime,lib,_,_,track,key,_=scene
    backup=tmp_path/'backup.zip';lib.backup(backup);Library.restore(backup,tmp_path/'restored')
    restored=Runtime(tmp_path/'restored')
    try:
        history=BrowserFill(Library(restored)).history(track,key)
        assert history[0]['state']=='interrupted'
        assert json.loads(history[0]['snapshot'])==attempt['snapshot']
    finally:restored.close()


def test_settings_only_accept_local_endpoint_and_confirmed_identity(tmp_path):
    settings=BrowserSettings(tmp_path)
    with pytest.raises(ValueError):settings.save({**ACCOUNT,'base_url':'https://example.com'})
    with pytest.raises(FillError):settings.save({**ACCOUNT,'account_id':''})
    settings.save(ACCOUNT);assert settings.load()==ACCOUNT


def test_stable_profile_id_not_list_position():
    client=BitBrowser();calls=[]
    client.profiles=lambda:[{'id':'other','seq':1},{'id':'fixed-id','seq':9}]
    def post(endpoint,payload):calls.append(payload);return {'http':'127.0.0.1:1234'}
    client._post=post
    assert client.open_profile('fixed-id')=='http://127.0.0.1:1234'
    assert calls==[{'id':'fixed-id'}]
    with pytest.raises(ValueError):client.open_profile('missing')
