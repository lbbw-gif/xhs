"""Restart the real UI with one of three images ready, using only fake AI."""
import json
from contextlib import contextmanager

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QPushButton
from xhs_assistant.app import MainWindow
from xhs_assistant.importers import Candidate,ImageInput
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.storage import Runtime
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from test_content_workflow_stages import finish_images


@contextmanager
def opened(root,tmp_path,identity=None):
    w=MainWindow(Runtime(root));h=w.library;ui=h.production
    try:
        if identity:
            track,key=identity;h.refresh_all(track);settle(h)
        else:
            track,_,product,photos=seed(h,tmp_path)
            h.service.import_items(track,[Candidate('note','n1','参考笔记','原文',
                images=[ImageInput(p) for p in photos],source_key='n1',fingerprint='v2')])
            SkillJobs(h.service).save_references(track,product,dict(product_paths=[photos[0]],wearing_paths=[photos[1]],instructions='替换耳饰'))
            key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents()
        p=ui.content_flow.panel;p.runtime.override,p.runtime.generated_root=fake(tmp_path)
        p.refresh();assert len(p.slots)==3
        yield w,h,ui,p,(track,key)
    finally:w.close();h.close_service()


def first_image(p):
    p.generate.click();wait(p.runtime)
    p.jobs.adopt_copy(p.batch['id'],p.candidate);p.ui.copy.switch_task();p.refresh()
    p.runtime.start(p.batch['id'],'image',slot=p.slots[0]['id']);wait(p.runtime)
    return p.jobs.images(p.batch['id'])[0]


def test_image_guidance_follows_original_through_reorder_restart_and_generation(tmp_path):
    def edit(panel, value, save=True):
        opened_editor = []

        def fill():
            dialog = APP.activeModalWidget()
            try:
                editor = dialog.findChild(QPlainTextEdit)
                opened_editor.append(editor.toPlainText())
                editor.setPlainText(value)
                button = QDialogButtonBox.Save if save else QDialogButtonBox.Cancel
                dialog.findChild(QDialogButtonBox).button(button).click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        assert panel.image_guidance_button.isVisible() and panel.image_guidance_button.isEnabled()
        QTimer.singleShot(0, fill)
        panel.image_guidance_button.click()
        assert len(opened_editor) == 1
        return opened_editor[0]

    root = tmp_path / 'data'
    cover_guide = '把耳饰稍微往下移\n保留发丝'
    other_guide = '略微拉近商品特写'
    with opened(root, tmp_path) as (_, _, ui, p, identity):
        cover, blank, other = [slot['id'] for slot in p.slots]
        assert p.batch is None
        assert edit(p, cover_guide) == ''
        p.gallery.setCurrentRow(2)
        assert edit(p, other_guide) == ''
        assert edit(p, '取消这次更改', save=False) == other_guide
        p.gallery.setCurrentRow(1)
        assert edit(p, '这条要删掉') == ''
        assert edit(p, '') == '这条要删掉'
        assert p.batch is None
        ui.reorder_images(p.gallery.context, [other, cover, blank], other)
        settle(ui.host)
        p.refresh()
        assert p.gallery.item(0).text() == '封面 · 有指导'
        assert p.gallery.item(1).text() == '2 · 有指导'
        assert p.gallery.item(2).text() == '3'

    with opened(root, tmp_path, identity) as (_, _, _, p, _):
        assert p.jobs.image_guidance(p.key) == {cover: cover_guide, other: other_guide}
        p.prepare()
        previous = p.batch['id']
        p.prepare()
        assert p.batch['id'] != previous
        p.generate.click()
        wait(p.runtime)
        p.confirm_generate.click()
        finish_images(p)
        for row, caption in enumerate(('封面', '2', '3')):
            p.gallery.setCurrentRow(row)
            assert p.image_guidance_button.isHidden()
            assert p.gallery.item(row).text() == caption
        rounds = p.jobs.rounds(p.batch['id'])
        payloads = [json.loads(record['request']) for record in rounds]
        assert 'image_guidance' not in payloads[0]
        assert [(p['slot_id'], p.get('image_guidance')) for p in payloads[1:]] == [
            (other, other_guide), (cover, cover_guide), (blank, None),
        ]
        first = rounds[1]
        prompt_path = p.jobs.directory(p.batch['id']) / 'rounds' / f"{first['ordinal']:04d}-image" / 'prompt.txt'
        sent = prompt_path.read_text(encoding='utf-8')
        assert other_guide in sent and '按指导做明确要求的局部调整' in sent
        p.gallery.setCurrentRow(0)
        p.image_feedback_toggle.click()
        p.redo.setChecked(True)
        p.image_feedback.setText('保留原图背景')
        p.redo_button.click()
        finish_images(p)
        redo_rounds = p.jobs.rounds(p.batch['id'])
        assert len(redo_rounds) == len(rounds) + 1
        redo = json.loads(redo_rounds[-1]['request'])
        assert redo['slot_id'] == other and redo['feedback'] == '保留原图背景'
        assert 'image_guidance' not in redo


def test_restart_generates_only_missing_images_and_preserves_first_result(tmp_path):
    root=tmp_path/'data'
    with opened(root,tmp_path) as (_,_,_,p,identity):
        for slot in p.slots[:2]:
            p.jobs.save_image_guidance(p.key, slot['id'], '稍微拉近主体')
        first=first_image(p);batch_id=p.batch['id'];session=p.batch['session_id']
    with opened(root,tmp_path,identity) as (_,_,_,p,_):
        assert p.workflow_state()['copy'] and p.batch['id']==batch_id
        p.gallery.setCurrentRow(0)
        assert p.image_guidance_button.isHidden() and p.gallery.item(0).text() == '封面'
        assert p.image_feedback_toggle.isVisible()
        p.gallery.setCurrentRow(1)
        assert p.image_guidance_button.isVisible() and p.gallery.item(1).text() == '2 · 有指导'
        assert not any(b.text() in ('沟通记录','打开当前任务记录') for b in p.findChildren(QPushButton))
        requested=[];override=p.runtime.override
        def capture(args,d,payload,s):
            requested.append((payload['slot_id'],s));return override(args,d,payload,s)
        p.runtime.override=capture
        p.confirm_generate.click();finish_images(p)
        assert requested==[(s['id'],session) for s in p.slots[1:]]
        assert next(v for v in p.jobs.images(batch_id) if v['id']==first['id'])==first
        assert len(p.jobs.images(batch_id))==3 and not p.flow.primary.isEnabled()


def test_missing_image_checkboxes_survive_selection_refresh_and_restart(tmp_path):
    root=tmp_path/'data'
    with opened(root,tmp_path) as (_,_,_,p,identity):
        first=first_image(p)
        for row in (1,2):
            p.gallery.setCurrentRow(row);APP.processEvents()
            assert not p.image_feedback_toggle.isHidden()
            if not p.image_feedback_toggle.isChecked():p.image_feedback_toggle.click()
            p.redo.click();p.flow.refresh();APP.processEvents()
            assert p.redo.isChecked() and not p.redo.isHidden()
        for row in (0,1,2):
            p.gallery.setCurrentRow(row);APP.processEvents()
            assert p.redo.isChecked()==(row!=0) and not p.image_feedback_panel.isHidden()
    with opened(root,tmp_path,identity) as (_,_,_,p,_):
        marked=[v['slot_id'] for v in p.jobs.choices(p.batch['id']) if v['redo']]
        assert set(marked)=={s['id'] for s in p.slots[1:]}
        p.jobs.save_image_guidance(p.key, p.slots[2]['id'], '适当调整背景')
        p.gallery.setCurrentRow(2);p.image_feedback_toggle.click()
        p.image_feedback.setText('保持原图背景');p.redo_button.click();finish_images(p)
        rounds=[r for r in p.jobs.rounds(p.batch['id']) if r['kind']=='image']
        assert [r['slot_id'] for r in rounds]==[s['id'] for s in p.slots]
        assert next(v for v in p.jobs.images(p.batch['id']) if v['id']==first['id'])==first
        payload = json.loads(rounds[-1]['request'])
        assert payload['image_guidance'] == '适当调整背景' and payload['feedback'] == '保持原图背景'


def test_start_failure_remains_visible_across_all_refreshes(tmp_path,monkeypatch):
    with opened(tmp_path/'data',tmp_path) as (_,_,_,p,_):
        first_image(p);before=len(p.jobs.rounds(p.batch['id']))
        def fail(*args,**kwargs):raise ValueError('模拟启动失败：文件被占用')
        monkeypatch.setattr(p.runtime,'start',fail)
        p.confirm_generate.click()
        for _ in range(5):APP.processEvents();p.flow.refresh()
        assert '文件被占用' in p.flow.message.text() and '文件被占用' in p.status_label.text()
        assert p.confirm_generate.isEnabled() and not p.queue and not p.runtime.running
        assert len(p.jobs.rounds(p.batch['id']))==before


@pytest.mark.parametrize('old_version',[False,True])
def test_restart_recovers_second_image_then_generates_only_third(tmp_path,monkeypatch,old_version):
    import xhs_assistant.codex_image_handoff as handoff
    root=tmp_path/'data'
    with opened(root,tmp_path) as (_,_,_,p,identity):
        first=first_image(p)
        with monkeypatch.context() as patch:
            if old_version:
                patch.setattr(handoff,'collect',lambda *a:(_ for _ in ()).throw(ValueError('旧版路径拼错拒收')))
            else:
                original=handoff.write_json
                def fail(path,value):
                    if path.name=='image-result.json':raise OSError('模拟清单写入失败')
                    return original(path,value)
                patch.setattr(handoff,'write_json',fail)
            p.runtime.start(p.batch['id'],'image',slot=p.slots[1]['id']);wait(p.runtime)
        record=p.jobs.rounds(p.batch['id'])[-1]
        directory=p.jobs.directory(p.batch['id'])/f"rounds/{record['ordinal']:04d}-image"
        if old_version:
            with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(type='turn.completed'))+'\n')
        original_process=(directory/'process.json').read_bytes()
        if not old_version:
            for file in p.runtime.generated_root.rglob('*.png'):file.unlink()
    with opened(root,tmp_path,identity) as (_,_,_,p,_):
        assert not p.recover_image.isHidden()
        before=len(p.jobs.rounds(p.batch['id']))
        override=p.runtime.override
        p.runtime.override=lambda *args:pytest.fail('Pending reception must block generation')
        p.confirm_generate.click();p.flow.refresh();APP.processEvents()
        assert '恢复已有图片' in p.flow.message.text() and '恢复已有图片' in p.status_label.text()
        assert len(p.jobs.rounds(p.batch['id']))==before
        p.recover_image.click();APP.processEvents()
        assert len(p.jobs.images(p.batch['id']))==2 and p.recover_image.isHidden()
        assert not p.flow.primary.isEnabled() and (directory/'process.json').read_bytes()==original_process
        assert p.jobs.round(record['id'])==record
        p.runtime.override=override;p.confirm_generate.click();finish_images(p)
        assert len(p.jobs.images(p.batch['id']))==3 and len(p.jobs.rounds(p.batch['id']))==before+1
        assert p.jobs.rounds(p.batch['id'])[-1]['slot_id']==p.slots[2]['id']
        assert next(v for v in p.jobs.images(p.batch['id']) if v['id']==first['id'])==first
