import json
from dataclasses import replace
from unittest.mock import Mock
import pytest
from xhs_assistant.browser_fill import FillError
from xhs_assistant.scoped_publication import PublicationScope, ScopedPublication, classify_receipt
from test_xhs_page import chromium, page
from test_image_processing import scene


def scope():
    return PublicationScope(json.dumps({'track_id':'t','draft_id':'d'}),json.dumps({
        'sequence':4,'base_url':'http://127.0.0.1:54345','profile_id':'p','account_id':'a','account_name':'name'}))


@pytest.mark.parametrize('field,value',[('sequence',1),('base_url','http://127.0.0.1:1234'),('account_id',''),('simulation',True)])
def test_scope_rejects_wrong_connection(field,value):
    s=scope();account={**s.account,field:value}
    with pytest.raises(FillError):replace(s,account_json=json.dumps(account))


@pytest.mark.parametrize('track,key,change',[('other','d',{}),('t','other',{}),('t','d',{'account_id':'other'})])
def test_wrong_task_or_account_rejected_before_database_or_network(track,key,change):
    s=scope();lib=Mock();service=ScopedPublication(lib,s)
    with pytest.raises(FillError):service.prepare(track,key,{**s.account,**change})
    lib.query.assert_not_called();lib.db.submit.assert_not_called()


def test_success_banner_requires_unique_trusted_note_id():
    identity='0123456789abcdef01234567'
    assert classify_receipt('发布成功',[]).state=='uncertain'
    assert classify_receipt('发布成功',['https://evil.invalid/explore/'+identity]).state=='uncertain'
    result=classify_receipt('发布成功',['https://www.xiaohongshu.com/explore/'+identity+'?xsec_token=secret'])
    assert result.state=='succeeded' and result.note_id==identity and 'secret' not in result.url
    assert classify_receipt('发布成功',['https://www.xiaohongshu.com/explore/'+identity,'https://www.xiaohongshu.com/explore/'+'a'*24]).state=='uncertain'


def test_failure_verification_and_no_signal():
    assert classify_receipt('发布失败：图片不符合要求',[]).state=='failed'
    assert classify_receipt('请完成验证',[]).state=='uncertain'
    assert classify_receipt('发布笔记\n发布',[]) is None


def test_closed_shadow_publish_button_only_clicks_correct_enabled_footer(page):
    from xhs_assistant.integrations.shadow_publish_button import ShadowPublishButton
    from xhs_assistant.integrations.publication_controls import PublicationControls
    page.set_content('<button onclick="window.wrong=true">发布</button><xhs-publish-btn submit-text="发布" submit-disabled="false" submit-loading="false"></xhs-publish-btn>')
    page.evaluate('''()=>{window.clicks=0;const host=document.querySelector('xhs-publish-btn');
      const root=host.attachShadow({mode:'closed'});
      root.innerHTML='<div><button class="ce-btn white">暂存离开</button><button class="ce-btn bg-red" aria-disabled="false" aria-busy="false">发布</button></div>';
      root.querySelector('.bg-red').onclick=()=>window.clicks++;
    }''')
    button=ShadowPublishButton(page)
    try:
        assert button.count()==1 and button.is_visible() and button.is_enabled()
        controls=PublicationControls(page,button,lambda:None,timeout=.01)
        page.locator('xhs-publish-btn').evaluate("e=>e.setAttribute('submit-disabled','true')")
        with pytest.raises(FillError):controls.submit()
        assert page.evaluate('window.clicks')==0
        page.locator('xhs-publish-btn').evaluate("e=>e.setAttribute('submit-disabled','false')")
        controls.submit()
        with pytest.raises(FillError):controls.submit()
        assert page.evaluate('window.clicks')==1 and not page.evaluate('!!window.wrong')
    finally:button.close()


def test_resume_verifies_existing_page_without_refill_and_clicks_once(scene):
    from contextlib import contextmanager
    from threading import Event
    from test_browser_fill import ready
    from test_publication import PublisherPage
    from xhs_assistant.review import Review
    _,prior=ready(scene);lib=scene[1]
    prior['snapshot']['account']['sequence']=4
    snap={k:v for k,v in prior['snapshot'].items() if k!='account'}
    lib.db.submit(lambda c:c.execute("UPDATE browser_fill_attempts SET state='interrupted',stage='发布前页面核验',snapshot=? WHERE id=?",(json.dumps(prior['snapshot']),prior['id']))).result()
    Review(lib).approve(snap['track_id'],snap['draft_id'],snap)
    s=PublicationScope(json.dumps(snap),json.dumps(prior['snapshot']['account']))
    service=ScopedPublication(lib,s)
    attempt=service.prepare(snap['track_id'],snap['draft_id'],s.account)
    class Page(PublisherPage):
        @property
        def wrapped(self):return self
        def set_checkpoint(self,callback):self.checkpoint=callback
        @contextmanager
        def connect(self,account):yield self
    p=Page(lib);p.scope=s
    verified={'verified':True,'account_id':s.account['account_id'],'product_id':snap['product']['external_id'],'spec':'test-spec'}
    assert '发布成功' in service.resume_verified(attempt,p,Event(),prior,verified)
    assert p.clicks==1 and p.calls==[]
    assert '未重复' in service.resume_verified(attempt,p,Event(),prior,verified)
    assert p.clicks==1


def receipt_response(identity='0123456789abcdef01234567'):
    return {'origin':'https://edith.xiaohongshu.com','path':'/web_api/sns/v2/note','http_status':200,
            'receipt_fields':{'success':True,'msg':'','data':{'id':identity}}}


def test_observed_receipt_contract_requires_both_success_page_and_exact_submit_response():
    url='https://creator.xiaohongshu.com/publish/success?source='
    response=receipt_response()
    assert classify_receipt('发布成功',[],[response],url).state=='succeeded'
    assert classify_receipt('发布成功',[],[response],'https://example.invalid/publish/success').state=='uncertain'
    for changed in ({'origin':'https://t2.xiaohongshu.com'},{'path':'/api/v2/collect'},
                    {'http_status':500},{'receipt_fields':{'success':False,'data':{'id':'0123456789abcdef01234567'}}}):
        assert classify_receipt('发布成功',[],[{**response,**changed}],url).state=='uncertain'
    assert classify_receipt('发布成功',[],[response,receipt_response('a'*24)],url).state=='uncertain'


def test_reconcile_captured_receipt_checks_note_identity_and_is_idempotent(scene):
    from threading import Event
    from test_publication import setup, PublisherPage
    from xhs_assistant.publication import PublicationResult
    service,attempt=setup(scene);lib=scene[1]
    p=PublisherPage(lib,PublicationResult('uncertain'));service.run(attempt,p,Event())
    # Synthetic account binding for the dedicated window-4 entry.
    attempt['snapshot']['account']['sequence']=4
    lib.db.submit(lambda c:c.execute('UPDATE browser_fill_attempts SET snapshot=? WHERE id=?',
                                     (json.dumps(attempt['snapshot']),attempt['id']))).result()
    snap={k:v for k,v in attempt['snapshot'].items() if k!='account'}
    scope4=PublicationScope(json.dumps(snap),json.dumps(attempt['snapshot']['account']))
    service=ScopedPublication(lib,scope4);identity='0123456789abcdef01234567'
    page={'url':'https://creator.xiaohongshu.com/publish/success','text':'发布成功'}
    published={'filter':'已发布','matches':1,'title':snap['copy']['title'],'card_text':'synthetic card',
               'attributes':{'data-impression':json.dumps({'noteTarget':{'value':{'noteId':identity}},
                    'index':{'value':{'channelTabName':'published'}}})}}
    with pytest.raises(FillError):service.reconcile_captured_receipt(attempt['id'],page,[receipt_response()],{**published,'title':'wrong'})
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='uncertain'
    assert service.reconcile_captured_receipt(attempt['id'],page,[receipt_response()],published).note_id==identity
    assert service.reconcile_captured_receipt(attempt['id'],page,[receipt_response()],published).note_id==identity
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
    assert not lib.query('SELECT * FROM publication_queue') and p.clicks==1
