import json
import pytest
from test_skill_jobs import env
from test_production_ui import APP, seed, settle
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.skill_jobs_ui import ReferenceDialog
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.app import MainWindow


def test_identical_reference_save_does_not_stale_earlier_batch(env):
    service,track,keys,_=env
    product=service.production.detail(track,keys[0])['product']['id']
    config=service.preferences(product)
    first=service.prepare(track,keys[0],config)
    service.prepare(track,keys[1],config)
    assert service.production.detail(track,keys[0])['product']==json.loads(first['request'])['product_snapshot']


def test_shared_references_remove_all_and_frozen_package(env):
    service,track,keys,tmp=env
    batch=service.prepare(track,keys[0],{})
    product=batch['product_id'];original=service.request(batch)
    prefs=service.preferences(product)
    paths=prefs['product_paths']
    service.save_references(track,product,{**prefs,'wearing_paths':paths,'product_size':'直径 1 cm'})
    record=service.library.list_products(track)[0]
    assert record['specs']=='直径 1 cm' and record['images']
    service.library.save_product(track,record['external_id'],name=record['name'],specs='2 cm',images=[],product_id=product)
    assert service.preferences(product)['product_paths']==[]
    assert service.preferences(product)['product_size']=='2 cm'
    assert service.preferences(product)['wearing_paths']
    service.save_references(track,product,{**service.preferences(product),'wearing_paths':[]})
    assert service.preferences(product)['wearing_paths']==[]
    with pytest.raises(ValueError,match='商品参考'):service.prepare(track,keys[1],service.preferences(product))
    assert service.request(batch)==original
    assert all(__import__('pathlib').Path(p).exists() for p in paths)


def test_legacy_migration_merges_once_and_does_not_resurrect_deleted_images(env):
    service,track,keys,tmp=env
    product=service.production.detail(track,keys[0])['product']['id']
    images=json.loads(service.library.list_products(track)[0]['images'])
    def legacy(c):
        c.execute('UPDATE products SET images=?,specs=? WHERE id=?',('[]','',product))
        c.execute('INSERT OR REPLACE INTO skill_preferences VALUES (?,?)',(product,json.dumps({'product_assets':images,'wearing_assets':images,'product_size':'3 cm','instructions':'保留场景'})))
        (c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=17'))
    service.db.submit(legacy).result()
    import shutil,sqlite3
    from contextlib import closing
    (tmp/'restored').mkdir()
    shutil.copytree(service.library.root/'assets',tmp/'restored/assets')
    def copy_database(c):
        with closing(sqlite3.connect(tmp/'restored/xhs.sqlite3')) as target:c.backup(target)
    service.db.submit(copy_database).result()
    runtime=Runtime(tmp/'restored')
    try:
        lib=Library(runtime);s=SkillJobs(lib);prefs=s.preferences(product)
        assert prefs['product_paths'] and prefs['wearing_paths'] and prefs['product_size']=='3 cm'
        s.save_references(track,product,{**prefs,'product_paths':[]})
        assert s.preferences(product)['product_paths']==[]
        assert not json.loads(lib.query('SELECT value FROM skill_preferences')[0]['value']).get('product_assets')
    finally:runtime.close()
    runtime=Runtime(tmp/'restored')
    try:assert SkillJobs(Library(runtime)).preferences(product)['product_paths']==[]
    finally:runtime.close()


def test_dialog_removal_syncs_library_without_changing_old_batch(tmp_path,monkeypatch):
    from PySide6.QtGui import QFont,QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    try:
        track,_,product,_=seed(host,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(host)
        batch=ui.skill_workspace.service.prepare(track,key,{})
        def edit(dialog):
            assert dialog.gallery.count()==1
            dialog.show();APP.processEvents();dialog.grab().save(str(tmp_path/'reference-dialog.png'))
            dialog.gallery.setCurrentRow(0);dialog.remove_button.click()
            assert dialog.value()['product_paths']==[]
            dialog.size.setText('4 cm');return ReferenceDialog.Accepted
        monkeypatch.setattr(ReferenceDialog,'exec',edit)
        ui.skill_workspace.edit_references();settle(host)
        assert json.loads(host.products[0]['images'])==[] and host.products[0]['specs']=='4 cm'
        assert ui.detail['product_paths']==[]
        assert ui.skill_workspace.service.request(batch)['references']
    finally:window.close();host.close_service()


def test_dialog_removes_selected_role_only(env):
    service,track,keys,_=env
    detail=service.production.detail(track,keys[0]);prefs=service.preferences(detail['product']['id'])
    dialog=ReferenceDialog(None,detail,{**prefs,'wearing_paths':prefs['product_paths']})
    try:
        dialog.gallery.setCurrentRow(1);dialog.remove_selected()
        assert dialog.product_paths and not dialog.wearing_paths
        dialog.gallery.setCurrentRow(0);dialog.remove_selected()
        assert not dialog.product_paths and dialog.gallery.count()==0
    finally:dialog.close()
