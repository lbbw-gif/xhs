from threading import Event
import pytest
from xhs_assistant.browser_sequences import parse_sequences
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.track_browser import TrackBrowserClient, TrackBrowserAdapter
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
from xhs_assistant.app import MainWindow
from tests.test_production_ui import APP, settle
from test_browser_fill_ui import poll


@pytest.mark.parametrize('text,expected', [
    ('1',[1]),('1~4',[1,2,3,4]),('1,3,4',[1,3,4]),
    ('４，1、2；3 1',[1,2,3,4]),('1 - 3,7至8',[1,2,3,7,8]),('',[]),
])
def test_parse(text,expected):
    assert parse_sequences(text)==expected


@pytest.mark.parametrize('text',['0','-1','4~1','1~10000000','1.5','a','1,,2','2147483648','1~','1/4'])
def test_bad_parse(text):
    # Repeated separators are harmless; reject malformed identifiers/ranges.
    if text=='1,,2':assert parse_sequences(text)==[1,2];return
    with pytest.raises(ValueError):parse_sequences(text)


def test_binding_multi_migration_and_restore(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime)
    a=lib.save_track('A');b=lib.save_track('B')
    lib.bind_track_browser(a,4)
    def downgrade(c):
        c.execute('ALTER TABLE track_browser_bindings RENAME TO multi')
        c.execute('CREATE TABLE track_browser_bindings (track_id TEXT PRIMARY KEY REFERENCES tracks(id),sequence INTEGER NOT NULL CHECK(sequence>0))')
        c.execute('INSERT INTO track_browser_bindings SELECT * FROM multi')
        for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources'): c.execute('DROP TABLE '+table)
        c.execute('DROP TABLE multi');c.execute('PRAGMA user_version=10')
    lib.db.submit(downgrade).result();runtime.close()
    runtime=Runtime(tmp_path/'data');lib=Library(runtime)
    try:
        assert lib.track_browser_sequences(a)==[4]
        lib.bind_track_browsers(a,[4,1,3,1]);lib.bind_track_browsers(b,[1,4])
        assert lib.track_browser_sequences(a)==[1,3,4]
        with pytest.raises(ValueError):lib.bind_track_browsers(a,[2,0])
        assert lib.track_browser_sequences(a)==[1,3,4]
        backup=tmp_path/'backup.zip';lib.backup(backup);Library.restore(backup,tmp_path/'restored')
        lib.delete_track(a);assert lib.track_browser_sequences(b)==[1,4]
    finally:runtime.close()
    runtime=Runtime(tmp_path/'restored')
    try:assert Library(runtime).track_browser_sequences(a)==[1,3,4]
    finally:runtime.close()


def test_transport_checks_unique_selected_mapping(monkeypatch):
    rows=[dict(id='one',seq=1),dict(id='four',seq=4)];opened=[]
    def request(self,path,payload):
        if path=='/browser/list':return {'list':rows}
        opened.append(payload);return {'http':'127.0.0.1:9222'}
    monkeypatch.setattr(TrackBrowserClient,'_request',request)
    client=TrackBrowserClient(1)
    with pytest.raises(FillError):client.open_profile('four')
    assert opened==[]
    assert client.open_profile('one')=='http://127.0.0.1:9222'
    rows[0]['seq']=2
    with pytest.raises(FillError):client.open_profile('one')
    rows[0]['seq']=1;rows.append(dict(id='duplicate',seq=1))
    with pytest.raises(FillError):client.open_profile('one')
    with pytest.raises(FillError):client._post('/browser/close',{'id':'one'})
    assert opened==[{'id':'one'}]


def test_ui_selection_and_stale_connection(tmp_path,monkeypatch):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production.browser
    gate=Event();calls=[]
    def bind(adapter):
        calls.append(adapter.sequence);gate.wait(3)
        return dict(sequence=adapter.sequence,account_name='测试',account_id='a',profile_id='one',base_url='http://127.0.0.1:54345')
    monkeypatch.setattr(TrackBrowserAdapter,'bind',bind)
    try:
        settle(h);a=h.service.save_track('A');b=h.service.save_track('B')
        h.service.bind_track_browsers(a,[1,2,3,4]);h.service.bind_track_browsers(b,[1])
        h.refresh_all(a);settle(h);h.navigate('账号连接')
        assert calls==[] and not h.account_connect.isEnabled()
        h.browser_choice.setCurrentIndex(h.browser_choice.findData(1))
        h.account_connect.click()
        # Simulate a context change while account lookup is in flight.
        h.tracks.setCurrentIndex(h.tracks.findData(b));settle(h)
        gate.set();poll(p)
        assert p.bound_account is None
        h.account_connect.click();poll(p)
        assert p.bound_account['sequence']==1
        h.service.bind_track_browsers(b,[1,4]);p.notify_workspace()
        assert p.bound_account is None and not p.start.isEnabled()
        h.browser_choice.setCurrentIndex(h.browser_choice.findData(4))
        h.account_connect.click();poll(p)
        assert p.bound_account['sequence']==4
        h.browser_choice.setCurrentIndex(h.browser_choice.findData(1))
        assert p.bound_account is None and not p.start.isEnabled()
        assert calls==[1,1,4]
    finally:gate.set();poll(p);settle(h);w.close();h.close_service()
