"""Distinct-color candidate generations catch stale original/adopted thumbnails."""
from contextlib import contextmanager
from pathlib import Path
from PySide6.QtCore import Qt,QSize
from PySide6.QtGui import QImage
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.library import sha
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from test_content_workflow_stages import workspace,finish_images


def assert_selected_matches(p,expected):
    item=p.gallery.currentItem();expected=Path(expected).resolve()
    assert Path(item.data(Qt.UserRole)).resolve()==expected
    assert Path(p.photo.current_path).resolve()==expected
    thumb=item.icon().pixmap(QSize(76,92)).toImage()
    large=p.photo.original.toImage();source=QImage(str(expected))
    color=source.pixelColor(source.width()//2,source.height()//2)
    assert thumb.pixelColor(thumb.width()//2,thumb.height()//2)==color
    assert large.pixelColor(large.width()//2,large.height()//2)==color


def generate(p,tmp_path):
    p.runtime.override,p.runtime.generated_root=fake(tmp_path,'variant')
    p.generate.click();wait(p.runtime);p.confirm_generate.click();finish_images(p)


def redo_current(p):
    if not p.image_feedback_toggle.isChecked():p.image_feedback_toggle.click()
    p.redo.click();p.redo_button.click();finish_images(p)


def test_initial_redo_history_and_task_switch_share_exact_image(workspace,tmp_path):
    _,h,ui,p=workspace
    key=ui.detail['draft']['id'];track=ui.detail['draft']['track_id'];product=ui.detail['product']['id']
    original={s['id']:(s['path'],sha(s['path'])) for s in p.slots}
    generate(p,tmp_path)
    for row in range(2):
        p.gallery.setCurrentRow(row);APP.processEvents()
        candidate=next(v for v in p.jobs.images(p.batch['id']) if v['id']==p.versions.currentData())
        assert_selected_matches(p,h.service.root/candidate['path'])
        assert not p.workflow_state()['images'] # Displaying a candidate does not adopt it.
    slot=p.selected_slot()['id'];first=p.versions.currentData();ids=p.gallery.slot_ids()
    item=p.gallery.currentItem();unchanged=p.gallery.item(0).data(Qt.UserRole)
    redo_current(p);latest=p.versions.currentData()
    assert latest!=first and p.gallery.currentItem() is item and p.gallery.slot_ids()==ids
    assert p.gallery.item(0).data(Qt.UserRole)==unchanged
    latest_path=next(h.service.root/v['path'] for v in p.jobs.images(p.batch['id']) if v['id']==latest)
    assert_selected_matches(p,latest_path)
    p.versions.setCurrentIndex(p.versions.findData(first));APP.processEvents()
    first_path=next(h.service.root/v['path'] for v in p.jobs.images(p.batch['id']) if v['id']==first)
    assert first_path!=latest_path;assert_selected_matches(p,first_path)
    p.versions.setCurrentIndex(0);APP.processEvents();assert_selected_matches(p,original[slot][0])
    p.versions.setCurrentIndex(p.versions.findData(latest));APP.processEvents();assert_selected_matches(p,latest_path)
    p.photo.begin_compare();assert Path(p.photo.current_path)!=latest_path
    assert Path(p.gallery.currentItem().data(Qt.UserRole))==latest_path # Holding intentionally previews original only.
    p.photo.end_compare();assert_selected_matches(p,latest_path)
    redo_current(p);second=p.versions.currentData();assert second!=latest
    second_path=next(h.service.root/v['path'] for v in p.jobs.images(p.batch['id']) if v['id']==second)
    assert_selected_matches(p,second_path)
    ui.reorder_images(p.gallery.context,ids[::-1],slot);settle(h)
    assert p.gallery.slot_ids()==ids[::-1] and p.selected_slot()['id']==slot
    assert_selected_matches(p,second_path)
    other=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
    ui.reload(other);settle(h);assert p.batch is None
    assert_selected_matches(p,p.selected_slot()['path'])
    ui.reload(key);settle(h);p.gallery.setCurrentRow(next(i for i,s in enumerate(p.slots) if s['id']==slot))
    assert p.versions.currentData()==second;assert_selected_matches(p,second_path)
    assert all(sha(path)==digest for path,digest in original.values())
    assert p.gallery.item(0).text()=='封面' and p.gallery.item(1).text()=='2'


def test_redo_preview_does_not_reuse_previously_adopted_thumbnail(workspace,tmp_path):
    _,h,_,p=workspace;generate(p,tmp_path)
    p.adopt_images_button.click();APP.processEvents();p.gallery.setCurrentRow(1)
    adopted=p.selected_slot()['path'];assert_selected_matches(p,adopted)
    redo_current(p)
    selected=next(v for v in p.jobs.images(p.batch['id']) if v['id']==p.versions.currentData())
    newest=h.service.root/selected['path'];assert newest!=adopted
    assert p.selected_slot()['path']==adopted # Preview refresh must not auto-adopt the new candidate.
    assert_selected_matches(p,newest)
    p.versions.setCurrentIndex(0);APP.processEvents();assert_selected_matches(p,adopted)


@contextmanager
def opened(root):
    w=MainWindow(Runtime(root));h=w.library
    try:yield w,h,h.production,h.production.content_flow.panel
    finally:w.close();h.close_service()


def test_redo_choice_and_thumbnail_pixels_survive_application_reopen(tmp_path):
    root=tmp_path/'data'
    with opened(root) as (w,h,ui,p):
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents()
        generate(p,tmp_path);p.gallery.setCurrentRow(1);redo_current(p)
        chosen=p.versions.currentData();slot=p.selected_slot()['id']
        expected=next(h.service.root/v['path'] for v in p.jobs.images(p.batch['id']) if v['id']==chosen)
        assert_selected_matches(p,expected)
    with opened(root) as (w,h,ui,p):
        h.refresh_all(t);settle(h);ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents()
        p.gallery.setCurrentRow(next(i for i,s in enumerate(p.slots) if s['id']==slot));APP.processEvents()
        assert p.versions.currentData()==chosen;assert_selected_matches(p,expected)
