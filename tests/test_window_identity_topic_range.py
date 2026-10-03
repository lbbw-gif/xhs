import json
from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock
import pytest
from test_production import setup
from test_image_processing import scene
from test_workbench_publication import approve
from test_xhs_page import chromium, page
from xhs_assistant.topics import Topics, parse_topics
from xhs_assistant.material_sampling import MaterialSampling
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.integrations.track_browser import TrackBrowserAdapter, TrackBrowserClient
from xhs_assistant.integrations.xhs_page import XhsPage
from xhs_assistant.workbench_publication import WorkbenchPublication
from xhs_assistant.local_fill import LocalPublicationAdapter


def test_range_defaults_migration_and_restart(tmp_path):
    root=tmp_path/'data';r=Runtime(root);lib=Library(r);t=lib.save_track('old');other=lib.save_track('new')
    Topics(lib).save_quantity(t,7)
    def old(c):
        c.execute('ALTER TABLE topic_preferences DROP COLUMN maximum')
        c.execute('PRAGMA user_version=15')
    lib.db.submit(old).result();r.close()
    r=Runtime(root)
    try:
        svc=Topics(Library(r));assert svc.quantity_range(t)==(7,7)
        assert svc.quantity_range(other)==(3,5)
        svc.save_range(t,(4,8));assert svc.quantity_range(other)==(3,5)
    finally:r.close()
    r=Runtime(root)
    try:assert Topics(Library(r)).quantity_range(t)==(4,8)
    finally:r.close()


@pytest.mark.parametrize('value',[(0,3),(4,3),(1,101),(1.5,3),(True,3),'3-5'])
def test_bad_ranges(value):
    with pytest.raises(ValueError):Topics.bounds(value)


def test_per_note_draw_and_adoption_preserves_default(setup,monkeypatch):
    lib,p,t,other,product,_=setup;svc=Topics(lib);svc.add(t,','.join(f'话题{i}' for i in range(12)))
    draws=iter([3,5,4])
    monkeypatch.setattr('xhs_assistant.topics.random.randint',lambda low,high:low if low==high else next(draws))
    sampling=MaterialSampling(p);result=sampling.create(t,product,'boost',None,3,topic_quantity=(3,5))
    assert [len(parse_topics(Copywriting(lib).get(t,k)['current']['topics'])) for k in result['keys']]==[3,5,4]
    assert all(f'第 {i} 篇：{n} 个话题' in ' '.join(result['hints']) for i,n in enumerate((3,5,4),1))
    monkeypatch.setattr('xhs_assistant.topics.random.randint',lambda low,high:4)
    same=sampling.create(t,product,'boost',None,2,topic_quantity=(3,5))
    assert all(f'第 {i} 篇：4 个话题' in ' '.join(same['hints']) for i in (1,2))
    monkeypatch.setattr('xhs_assistant.topics.random.randint',lambda low,high:low)
    assert svc.quantity_range(t)==(3,5)
    key=result['keys'][0];candidate=sampling.candidate(t,key,'topics',(8,8))
    sampling.adopt(t,key,candidate)
    assert len(parse_topics(Copywriting(lib).get(t,key)['current']['topics']))==8
    assert svc.quantity_range(t)==(3,5)
    small=sampling.candidate(t,key,'topics',(100,100))
    assert '已取全部' in ' '.join(small['hints'])
    assert len(parse_topics(small['values']['topics']))==len(svc.list(t))


def test_bind_and_connect_never_open_account_helper(page,monkeypatch):
    adapter=TrackBrowserAdapter(3)
    monkeypatch.setattr(TrackBrowserClient,'profiles',lambda _: [{'id':'three','seq':3}])
    context=Mock();context.pages=[page]
    @contextmanager
    def browser(*args):yield context
    monkeypatch.setattr(adapter,'browser',browser)
    monkeypatch.setattr(adapter,'account',Mock(side_effect=AssertionError('must not read account')))
    account=adapter.bind()
    assert account['sequence']==3 and account['account_id']==account['account_name']==''
    with adapter.connect(account) as wrapped:
        assert wrapped.home is None
        page.locator('.user-info').evaluate('e=>e.remove()')
        wrapped.guard('test')
        assert wrapped.inspect()['account_id']==''
    context.new_page.assert_not_called()


def test_window_only_verify_never_reads_or_reloads_home(page,monkeypatch):
    account={'identity_mode':'window','account_id':'','account_name':'','sequence':3,'profile_id':'three'}
    home=Mock();home.reload.side_effect=AssertionError('must not refresh home')
    a=XhsPage(page,home,account);a.selected_spec='银色'
    monkeypatch.setattr(a,'images_match',lambda _:True)
    page.locator('.user-info').evaluate('e=>e.remove()')
    page.get_by_placeholder('填写标题会有更多赞哦').fill('标题')
    page.locator('.tiptap').fill('正文')
    page.evaluate("()=>{document.querySelector('#selected').innerHTML='<div class=draggable-good-card-container><div>商品ID: exact-id</div><div>规格: 银色</div></div>'}")
    snapshot={'account':account,'copy':{'title':'标题','body':'正文','topics':''},'product':{'external_id':'exact-id'},'images':[]}
    assert a.verify(snapshot)['verified'];home.reload.assert_not_called()


def test_window_publication_no_account_and_legacy_resume(scene):
    approve(scene);_,lib,_,_,track,key,_=scene;lib.bind_track_browsers(track,[3])
    old={'base_url':'http://127.0.0.1:54345','profile_id':'three','sequence':3,'account_id':'old','account_name':'old name'}
    current={**old,'identity_mode':'window','account_id':'','account_name':''}
    service=WorkbenchPublication(lib);prior=service.prepare(track,key,old);service.update(prior['id'],'failed','填写话题')
    attempt=service.prepare_resume(track,key,current)
    class Adapter(LocalPublicationAdapter):
        expected_account=current
        @contextmanager
        def connect(self,account):yield self
        def inspect(self):return {'empty':False,'account_id':'different'}
        def resume_topics(self,snapshot,files):
            self.copy=snapshot['copy'];self.images=[{'sha256':x['sha256']} for x in snapshot['images']]
    a=Adapter(Event(),delay=0);assert '发布成功' in service.run(attempt,a,Event());assert a.clicks==1
    from xhs_assistant.publication_history import PublicationHistory
    row=PublicationHistory(lib).list(track)[0]
    assert row['window']=='3' and row['profile_id']=='three' and row['account_id']==row['account_name']==''


def test_range_widget_validation():
    from tests.test_production_ui import APP
    from xhs_assistant.topic_ui import TopicRange
    w=TopicRange();w.setValue((4,8));assert w.value()==(4,8)
    w.minimum.setValue(9);assert '不能大于' in w.error.text()
    w.maximum.setValue(10);assert w.error.text()==''
