import time
import pytest
from threading import Event
from PySide6.QtCore import Qt,QPoint,QTimer
from PySide6.QtWidgets import QDialog,QVBoxLayout,QLineEdit,QPushButton,QApplication,QDialogButtonBox
from tests.test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.provenance import parse_result, matching
from xhs_assistant.media_network import MediaServiceError
from test_image_processing import success_runner
from test_media_services import response
from content_fixtures import live_ready, reviewed


def ready_ui(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    track,_,product,_=seed(host,tmp_path)
    key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
    copy=Copywriting(host.service);current=copy.get(track,key)['current']
    copy.save(track,key,current['revision'],{'title':'核对后的标题'})
    ContentProgress(host.service).confirm(track,key,'copy',current['revision']+1)
    ui.reload(key);settle(host)
    settings=ui.processing.service.settings();exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture');settings['executable']=str(exe)
    ui.processing.media.timer.stop()
    ui.processing.media.checks.settings.save({'enabled':True,'api_key':'synthetic-only','timeout':15})
    detail=ui.service.detail(track,key)
    reviewed(host.service,track,key)
    jobs=ui.processing.service.submit(track,key,detail['draft']['revision'],[s['id'] for s in ui.active_slots()],settings)
    ui.processing.service.run(jobs,settings,runner=success_runner)
    ui.show_task();settle(host)
    return window,host,ui,track,key


def test_official_results_are_visible_and_failed_check_does_not_gate_review(tmp_path):
    window,host,ui,track,key=ready_ui(tmp_path)
    try:
        service=ui.processing.media.checks;records=service.records(key)
        service.run_one(records[0]['id'],Event(),lambda *args:parse_result(response('detected','not_detected','trusted','OpenAI')))
        def fail(*args):raise MediaServiceError('模拟网络失败','network')
        service.run_one(records[1]['id'],Event(),fail)
        ui.content_flow.switch(2);APP.processEvents();ui.content_flow.refresh()
        cards=ui.content_flow.clean_cards
        assert any('C2PA（OpenAI 信号）：检出' in r['detection'].text() for r in cards.rows)
        assert any('失败' in r['detection'].text() for r in cards.rows)
        assert all(r['status'].text()=='本地处理完成' for r in cards.rows)
        live_ready(host.service, track, key)
        ui.content_flow.switch(3);APP.processEvents()
        assert ui.content_flow.index==3
        assert ui.content_flow.primary.isEnabled()
        ui.content_flow.review_preview.gallery.setCurrentRow(1)
        assert ui.content_flow.review_preview.provenance.text()==ui.processing.media.text_for(ui.active_slots()[1])
        assert '检测记录' in ui.content_flow.review_preview.provenance.toolTip()
    finally:window.close();host.close_service()


def test_permission_pause_requires_manual_resume_and_stop_is_terminal(tmp_path,monkeypatch):
    window,host,ui,track,key=ready_ui(tmp_path)
    media=ui.processing.media
    try:
        original=media.checks.run_one
        def denied(*args):raise MediaServiceError('模拟权限不足','permission')
        monkeypatch.setattr(media.checks,'run_one',lambda key,cancel:original(key,cancel,denied))
        media.poll()
        assert '总上限 15 秒' in media.status.text()
        end=time.monotonic()+4
        while media.future is not None and time.monotonic()<end:
            APP.processEvents();time.sleep(.01);media.poll()
        assert media.pause['kind']=='permission' and media.future is None
        pending=media.checks.pending();assert pending
        for _ in range(3):media.poll()
        assert media.checks.pending()==pending and media.future is None
        media.stop_checks()
        assert media.checks.pending()==[]
        assert any(r['state']=='cancelled' for r in media.checks.records(key))
        until=time.time()+300
        media.pause={'message':'模拟限流','until':until}
        media.stop_checks();media.resume_checks()
        assert media.pause['until']==until
        dialog=QDialog();layout=QVBoxLayout(dialog)
        enabled,secret,limit,check,_=media.settings_fields(layout)
        assert secret.echoMode()==secret.EchoMode.Password
        assert limit.minimum()==10 and limit.maximum()==300
        dialog.close()
    finally:window.close();host.close_service()


def test_damaged_detection_configuration_can_be_replaced_in_settings(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host)
        media.checks.settings.path.write_text('{damaged',encoding='utf-8')
        dialog=QDialog();layout=QVBoxLayout(dialog)
        enabled,secret,limit,check,_=media.settings_fields(layout)
        assert not enabled.isChecked() and secret.text()=='' and limit.value()==90
        assert '配置无法读取' in ' '.join(label.text() for label in dialog.findChildren(__import__('PySide6.QtWidgets',fromlist=['QLabel']).QLabel))
        dialog.close()
    finally:settle(host);window.close();host.close_service()


def test_old_component_reply_is_discarded_after_tool_selection_changes(tmp_path):
    from concurrent.futures import Future
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host);media.timer.stop()
        old_generation=media.generation
        result=Future();media.update_future=result
        media.select_component(str(tmp_path/'new-unknown.exe'))
        result.set_result((old_generation,{'known':True},None,'old-tool-error'))
        media.poll()
        assert not media.identity['known'] and 'old-tool-error' not in media.update_message
        assert media.update_future is None
    finally:settle(host);window.close();host.close_service()


def test_clean_action_buttons_share_horizontal_row_even_when_status_wraps(tmp_path):
    window,host,ui,track,key=ready_ui(tmp_path)
    try:
        host.navigate('任务编排');ui.content_flow.switch(2)
        media=ui.processing.media
        media.status.setText('用于检查多行状态提示不会影响操作按钮对齐。'*30)
        for width,height in ((1920,1080),(1180,860)):
            window.showNormal();window.resize(width,height);window.show();APP.processEvents()
            buttons=(ui.processing.configure,media.current,media.batch)
            centers=[b.mapTo(window,QPoint(0,b.height()//2)).y() for b in buttons]
            assert max(centers)-min(centers)<=1
            assert all(b.isVisible() for b in buttons)
            assert media.status.mapTo(window,QPoint(0,0)).y()>max(b.mapTo(window,QPoint(0,b.height())).y() for b in buttons)
    finally:settle(host);window.close();host.close_service()


def test_github_rate_limit_disables_repeated_requests_and_preserves_other_service(tmp_path,monkeypatch):
    from concurrent.futures import Future
    from test_media_services import IDENTITY
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host);media.timer.stop()
        monkeypatch.setattr('xhs_assistant.media_services_ui.identify',lambda path:dict(IDENTITY))
        media.select_component('fixture.exe')
        future=Future();media.update_future=future
        future.set_result((media.generation,dict(IDENTITY),None,{'message':'匿名 API 额度已用完','kind':'rate_limit','retry_after':300}))
        media.poll()
        assert media.updates.cooldown()>0 and media.pause is None
        assert '可手动重试时间' in media.update_message
        monkeypatch.setattr(media.pool,'submit',lambda *args:pytest.fail('Cooldown must not start another worker'))
        media.check_updates(executable='fixture.exe')
        assert media.update_future is None
        dialog=QDialog();layout=QVBoxLayout(dialog)
        _,_,_,check,_=media.settings_fields(layout)
        assert not check.isEnabled() and '限流等待' in check.text()
        dialog.close()
    finally:settle(host);window.close();host.close_service()


def test_github_settings_save_clear_and_old_request_do_not_modify_openai(tmp_path):
    from concurrent.futures import Future
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host);media.timer.stop()
        media.checks.settings.save({'enabled':False,'api_key':'synthetic-openai-only','timeout':90})
        original=media.checks.settings.path.read_bytes()
        dialog=QDialog();layout=QVBoxLayout(dialog);media.settings_fields(layout)
        token=next(w for w in dialog.findChildren(QLineEdit) if w.accessibleName()=='GitHub Token（可选）')
        assert token.echoMode()==QLineEdit.Password and token.text()==''
        old_generation=media.generation;old=Future();media.update_future=old
        token.setText('github_pat_synthetic_only')
        next(b for b in dialog.findChildren(QPushButton) if b.text()=='保存 GitHub Token').click()
        assert media.github.load()=='github_pat_synthetic_only' and media.generation>old_generation
        assert media.checks.settings.path.read_bytes()==original
        old.set_result((old_generation,{'known':False,'message':'old reply'},None,{'message':'old error','kind':'network','retry_after':0}))
        media.poll();assert 'old error' not in media.update_message
        next(b for b in dialog.findChildren(QPushButton) if b.text()=='清除已保存 Token').click()
        assert token.text()=='' and media.github.load()==''
        assert media.checks.settings.path.read_bytes()==original
        dialog.close()
    finally:settle(host);window.close();host.close_service()


def test_github_outer_save_and_update_worker_use_saved_token(tmp_path,monkeypatch):
    from test_media_services import IDENTITY,fetch_updates,Session,update_responses,BASELINE
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production;media=ui.processing.media
    try:
        settle(host);media.timer.stop()
        settings=ui.processing.service.settings();exe=tmp_path/'fixture.exe';exe.write_bytes(b'fixture')
        ui.processing.service.save_settings({**settings,'executable':str(exe)})
        monkeypatch.setattr('xhs_assistant.media_services_ui.identify',lambda path:dict(IDENTITY))
        def save_dialog():
            dialog=QApplication.activeModalWidget()
            token=next(w for w in dialog.findChildren(QLineEdit) if w.accessibleName()=='GitHub Token（可选）')
            token.setText('github_pat_synthetic_only')
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
        QTimer.singleShot(0,save_dialog);ui.processing.settings_dialog()
        assert media.github.load()=='github_pat_synthetic_only'
        captured=[]
        result=fetch_updates(IDENTITY,session=Session(update_responses(head=BASELINE)))
        def network(operation,arguments,*args):
            captured.append((operation,arguments));return result
        monkeypatch.setattr('xhs_assistant.media_services_ui.run_network',network)
        media.check_updates()
        end=time.monotonic()+3
        while media.update_future is not None and time.monotonic()<end:
            APP.processEvents();time.sleep(.01);media.poll()
        assert media.update_future is None and captured[0][1]['token']=='github_pat_synthetic_only'
        assert captured[0][1]['include_source'] is False
        assert 'github_pat_synthetic_only' not in media.updates.path.read_text()
    finally:settle(host);window.close();host.close_service()


def test_github_bad_config_never_falls_back_and_can_be_repaired(tmp_path,monkeypatch):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host);media.timer.stop();media.github.path.write_text('{bad',encoding='utf-8')
        monkeypatch.setattr(media.pool,'submit',lambda *args:pytest.fail('Bad credentials must not start a request'))
        media.check_updates()
        assert media.update_future is None and '未改用匿名请求' in media.update_message
        dialog=QDialog();layout=QVBoxLayout(dialog);fields=media.settings_fields(layout)
        token=next(w for w in dialog.findChildren(QLineEdit) if w.accessibleName()=='GitHub Token（可选）')
        assert token.text()==''
        token.setText('replacement-synthetic');assert fields[4]()
        assert media.github.load()=='replacement-synthetic'
        dialog.close()
    finally:settle(host);window.close();host.close_service()


def test_github_credentials_follow_library_switch_without_copying(tmp_path):
    from xhs_assistant.library import Library
    from xhs_assistant.component_updates import GitHubSettings
    window=MainWindow(Runtime(tmp_path/'first'));host=window.library;media=host.production.processing.media
    other=Runtime(tmp_path/'second')
    try:
        settle(host);media.github.save('first-synthetic')
        GitHubSettings(other.root).save('second-synthetic')
        media.switch_library(Library(other));media.timer.stop()
        assert media.github.load()=='second-synthetic'
        media.switch_library(host.service);media.timer.stop()
        assert media.github.load()=='first-synthetic'
    finally:settle(host);window.close();host.close_service();other.close()


def test_only_higher_official_release_triggers_automatic_dialog(tmp_path,monkeypatch):
    from concurrent.futures import Future
    from test_media_services import IDENTITY,fetch_updates,Session,update_responses
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;media=host.production.processing.media
    try:
        settle(host);media.timer.stop();shown=[]
        monkeypatch.setattr(media,'show_update',lambda:shown.append(media.update_message))
        def deliver(tag,manual=False):
            result=fetch_updates(IDENTITY,session=Session(update_responses(tag)))
            result['ahead']=32
            future=Future();media.update_future=future;media.manual_update=manual
            future.set_result((media.generation,dict(IDENTITY),result,''));media.poll()
        deliver('v0.7.0')
        assert shown==[] and '未发现正式新版' in media.update_message
        assert '源码参考' in media.update_message and '32 次提交' in media.update_message
        deliver('v0.8.0');assert len(shown)==1 and '正式新版：v0.8.0' in shown[0]
        deliver('v0.8.0');assert len(shown)==1
        deliver('v0.7.0',manual=True)
        assert len(shown)==2 and '未发现正式新版' in shown[1]
    finally:settle(host);window.close();host.close_service()
