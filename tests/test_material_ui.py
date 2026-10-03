from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from tests.test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.material_ui import MaterialDialog
from xhs_assistant.material_sampling import MaterialSampling, KINDS
from xhs_assistant.importers import Candidate, ImageInput


def test_direct_create_clears_filters_and_selects_first(tmp_path):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path);h.search.setText('无匹配');p.task_filter.setCurrentIndex(p.task_filter.findData('已发布'))
        form=h.plan_form;form.sync();form.mode.setCurrentIndex(1);form.quantity.setValue(3)
        form.preview();settle(h)
        keys=h.service.query('SELECT id FROM drafts ORDER BY rowid')
        assert p.copy.key==keys[0]['id'] and p.tasks.count()==3
        assert not h.search.text() and p.task_filter.currentData()=='制作中'
        assert not p.queue_only.isChecked()
        assert p.queue_hint.text()=='已创建 3 篇笔记。'
        assert len(p.resample_button.menu().actions())==6
        assert p.copy.random_button.isHidden() and p.copy.random_topics_button.isHidden()
        assert p.copy.generate_button.text()=='AI 改写所选字段'
    finally:w.close();h.close_service()


def test_candidate_dialog_cancel_quantity_and_adopt_only_current(tmp_path):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,photos=seed(h,tmp_path)
        for i in (2,3):h.service.import_items(track,[Candidate('note',str(i),'标题'+str(i),'正文'+str(i),topics='话题'+str(i),images=[ImageInput(photos[i-1])],source_key=str(i),fingerprint='v1')])
        keys=MaterialSampling(p.service).create(track,product,'boost',None,2)['keys'];p.reload(keys[0]);settle(h)
        p.check_tasks(True);cw=p.copy.service;other=cw.get(track,keys[1])
        p.copy.fields['title'].setChecked(False);p.copy.fields['body'].setChecked(True)
        for kind in KINDS:
            old=cw.get(track,keys[0]);dialog=MaterialDialog(p,kind)
            assert dialog.candidate is not None,dialog.hint.text()
            assert cw.get(track,keys[0])==old
            dialog.reject();assert cw.get(track,keys[0])==old
            dialog=MaterialDialog(p,kind)
            if 'topics' in KINDS[kind]:
                dialog.quantity.setValue(tuple(n+1 for n in dialog.quantity.value()));assert not dialog.adopt_button.isEnabled()
                dialog.roll();assert dialog.adopt_button.isEnabled()
            values=dialog.candidate['values'];dialog.adopt();settle(h)
            assert cw.get(track,keys[1])==other
            for f,v in values.items():
                if f!='images':assert p.copy.editors[f].toPlainText()==v
            assert len(p.checked_tasks())==2
            assert not p.copy.fields['title'].isChecked() and p.copy.fields['body'].isChecked()
        # A stale dialog must not overwrite later manual text.
        dialog=MaterialDialog(p,'title');current=cw.get(track,keys[0])['current']
        cw.save(track,keys[0],current['revision'],{'title':'外部新编辑'})
        dialog.adopt();settle(h)
        assert '过期' in dialog.hint.text() and not dialog.adopt_button.isEnabled()
        assert cw.get(track,keys[0])['current']['title']=='外部新编辑'
    finally:w.close();h.close_service()
