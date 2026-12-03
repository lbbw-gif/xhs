"""Offline regressions for the user's BETA screenshot and actual 400-model error."""
import json
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from xhs_assistant.codex_runtime import CodexRuntime,CodexJobs,settings,describe_cli_error
from xhs_assistant.product_widgets import ProductComboBox,ProductDelegate,PRODUCT_ROLE
from xhs_assistant.content_unified_ui import CodexSettings
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from test_production_ui import APP,seed,settle
from test_codex_formal import sample,fake,wait


@pytest.mark.parametrize('height',[40,48,76])
def test_product_image_stays_inside_compact_selector(tmp_path,monkeypatch,height):
    from PIL import Image
    path=tmp_path/'portrait.png';Image.new('RGB',(60,140),'blue').save(path)
    box=ProductComboBox();box.addItem('商品','p');box.setItemData(0,dict(name='商品',external_id='p',paths=[str(path)]),PRODUCT_ROLE)
    recorded=[];original=ProductDelegate.draw_image
    def draw(painter,rect,path,*,pending=False):
        recorded.append((rect,painter.clipBoundingRect().toAlignedRect()))
        original(painter,rect,path,pending=pending)
    monkeypatch.setattr(box.delegate,'draw_image',draw)
    box.setFixedSize(360,height);box.show();APP.processEvents();box.grab()
    assert recorded and all(clip.contains(rect) for rect,clip in recorded)
    assert all(rect.width()==rect.height() and rect.height()<=height-4 for rect,_ in recorded)
    box.close()


def test_cleaner_copy_layout_and_model_choice_preserve_config(tmp_path):
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production
    try:
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents();panel=ui.content_flow.panel
        assert not any('红色删除线：删除内容' in label.text() for label in panel.findChildren(QLabel))
        for editor in (ui.copy.editors['title'],panel.candidates['title']):
            assert editor.verticalScrollBarPolicy()==Qt.ScrollBarAlwaysOff
            assert editor.horizontalScrollBarPolicy()==Qt.ScrollBarAlwaysOff
        config={**settings(h.service),'model':'gpt-6.1-luna'}
        h.service.db.set('codex_settings',json.dumps(config))
        dialog=CodexSettings(panel)
        assert dialog.windowTitle()=='Codex 设置' and not hasattr(dialog,'prompts')
        assert dialog.model.currentText()=='gpt-6.1-luna'  # No silent model replacement.
        assert dialog.model.findText('gpt-6.1-sol')>=0 and dialog.model.findText('gpt-6-luna')>=0
        assert dialog.model.findText('gpt-6.1-luna')==-1
        dialog.model.setCurrentIndex(dialog.model.findText('gpt-6.1-sol'))
        assert dialog.model.currentText()=='gpt-6.1-sol'
        dialog.model.setCurrentIndex(dialog.model.findText('gpt-6-luna'));dialog.save()
        assert settings(h.service)['model']=='gpt-6-luna'
        assert h.service.query('SELECT * FROM codex_rounds')==[]
        assert h.recent_avoid_spin.value()==10
        h.recent_avoid_spin.setValue(6);h.save_recent_avoid_setting()
        from xhs_assistant.material_sampling import recent_avoid_count
        assert recent_avoid_count(h.service)==6 and '近 6 篇' in h.recent_avoid_hint.text()
    finally:w.close();h.close_service()


def test_real_failure_shape_shows_model_error_without_retry(sample,tmp_path):
    _,lib,t,key=sample;lib.db.set('codex_settings',json.dumps({**settings(lib),'model':'gpt-6.1-luna'}))
    jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));override,generated=fake(tmp_path,'model_error')
    runner=CodexRuntime(lib,command_override=override,generated_root=generated);outcomes=[];runner.completed.connect(outcomes.append)
    runner.start(batch['id'],'copy');wait(runner)
    assert len(jobs.rounds(batch['id']))==1 and jobs.rounds(batch['id'])[0]['state']=='failed'
    assert 'gpt-6.1-luna' in outcomes[-1]['error'] and 'Codex 设置' in outcomes[-1]['error']
    assert '未自动换模型或重试' in outcomes[-1]['error'] and not jobs.copies(batch['id'])
    assert settings(lib)['model']=='gpt-6.1-luna' and not runner.timer.isActive()


@pytest.mark.parametrize('values,stderr,expected',[
    ([dict(message=json.dumps(dict(error=dict(code='model_not_found',message='unsupported'))))],'','模型'),
    ([],"The 'gpt-6.1-luna' model is not supported when using Codex with a ChatGPT account.",'模型'),
    ([dict(code='invalid_api_key',message='invalid auth')],'','登录'),
    ([dict(code='rate_limit_exceeded',message='429')],'','额度'),
    ([], 'TLS certificate verify error','网络'),
    ([], 'unknown error Bearer private-token sk-secretkey123456','已隐藏'),
])
def test_cli_failure_translation(values,stderr,expected):
    message=describe_cli_error(values,stderr,1,'gpt-6.1-luna')
    assert expected in message and 'private-token' not in message and 'sk-secretkey123456' not in message
