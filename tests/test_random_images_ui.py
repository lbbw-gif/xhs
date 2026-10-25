from pathlib import Path
from PySide6.QtCore import Qt
from tests.test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.importers import Candidate,ImageInput
from xhs_assistant.material_ui import MaterialDialog
from xhs_assistant.material_sampling import MaterialSampling
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.content_progress import ContentProgress


def test_random_button_updates_both_steps_preserves_copy_and_survives_restart(tmp_path,monkeypatch):
    root=tmp_path/'data';window=MainWindow(Runtime(root));host=window.library;ui=host.production
    try:
        track,_,product,photos=seed(host,tmp_path)
        host.service.import_items(track,[Candidate('note','other','另一参考','另一正文',images=[ImageInput(photos[2])],source_key='other',fingerprint='v1')])
        keys=MaterialSampling(ui.service).create(track,product,'boost',None,2)['keys'];key=keys[0]
        copy=Copywriting(host.service);current=copy.get(track,key)['current'];copy.save(track,key,current['revision'],{'title':'手动核对过的标题'})
        saved=copy.get(track,key)['current'];ContentProgress(host.service).confirm(track,key,'copy',saved['revision'])
        from xhs_assistant.skill_jobs import SkillJobs,batch_matches_media
        old_batch=SkillJobs(host.service).prepare(track,key,{})
        other=ui.service.detail(track,keys[1])
        ui.reload(key);settle(host);ui.content_flow.switch(1);APP.processEvents()
        assert ui.content_flow.index==0 and ui.content_flow.random_images.isEnabled()
        original=[s['path'] for s in ui.active_slots()]
        calls=[]
        def adopt_dialog(dialog):
            calls.append(dialog.kind)
            assert dialog.kind=='images'
            dialog.adopt()
        monkeypatch.setattr(MaterialDialog,'exec',adopt_dialog)
        ui.content_flow.random_images.click();settle(host);APP.processEvents()
        assert calls==['images'] and ui.content_flow.index==0
        expected=[s['path'] for s in ui.active_slots()]
        assert expected!=original and len(expected)!=len(original)
        assert [s['path'] for s in ui.content_flow.preview_slots]==expected
        assert Path(ui.content_flow.preview_image.current_path)==expected[0]
        assert ui.gallery.currentRow()==0
        assert copy.get(track,key)['current']==saved
        assert ContentProgress(host.service).state(track,key)['copy']
        assert not batch_matches_media(old_batch,ui.service.detail(track,key))
        assert not ContentProgress(host.service).state(track,key)['images']
        assert ui.service.detail(track,keys[1])==other
        ui.content_flow.switch(0);APP.processEvents()
        assert [s['path'] for s in ui.content_flow.preview_slots]==expected
        assert [Path(ui.copy.gallery.item(i).data(Qt.UserRole)) for i in range(ui.copy.gallery.count())]==expected
    finally:window.close();host.close_service()
    again=Runtime(root)
    try:
        from xhs_assistant.library import Library
        from xhs_assistant.production import Production
        assert [s['path'] for s in Production(Library(again)).detail(track,key)['slots'] if s['active']]==expected
    finally:again.close()


def test_resampling_service_rejects_running_processing(scene):
    import pytest
    from test_image_processing import submit
    _,lib,p,processing,track,key,settings=scene
    service=MaterialSampling(p);candidate=service.candidate(track,key,'images')
    submit(scene)
    with pytest.raises(ValueError,match='处理图片'):service.adopt(track,key,candidate)


from test_image_processing import scene
