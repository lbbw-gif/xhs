import json
from unittest.mock import Mock
import pytest
from xhs_assistant.startup import select_data_directory
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.app import MainWindow
from tests.test_production_ui import APP, settle


def test_remembered_directory_and_isolation(tmp_path):
    root=tmp_path/'saved'
    r=Runtime(root);r.close()
    write_json(tmp_path/'settings.json', {'data_dir':str(root)})
    assert select_data_directory(tmp_path,frozen=True)==(root,tmp_path/'settings.json')
    source,settings=select_data_directory(tmp_path)
    assert source==tmp_path/'artifacts/gui-development/data'
    assert settings==tmp_path/'artifacts/gui-development/settings.json'
    assert select_data_directory(tmp_path,frozen=True,explicit=tmp_path/'explicit')==(tmp_path/'explicit',None)
    assert select_data_directory(tmp_path,frozen=True,self_test=tmp_path/'check')==(tmp_path/'check/data',None)
    initial, prefs = select_data_directory(tmp_path, initial=tmp_path/'release-data')
    assert initial == tmp_path/'release-data'
    write_json(prefs, {'data_dir':str(root)})
    assert select_data_directory(tmp_path, initial=tmp_path/'release-data') == (root,prefs)
    assert select_data_directory(tmp_path, frozen=True, initial=tmp_path/'release-data') == (root, tmp_path/'settings.json')


@pytest.mark.parametrize('value',[{'data_dir':'relative'}, {'data_dir':123}, {}, {'data_dir':'Z:/missing-library'}, 'bad json'])
def test_bad_saved_directory_never_creates_empty_library(tmp_path,value):
    p=tmp_path/'settings.json'
    p.write_text(value if isinstance(value,str) else json.dumps(value),encoding='utf-8')
    with pytest.raises(ValueError,match='未创建空资料库'):
        select_data_directory(tmp_path,frozen=True)
    assert not (tmp_path/'artifacts').exists()


def test_gui_switch_remembered_after_restart(tmp_path):
    prefs=tmp_path/'settings.json';target=tmp_path/'new';target.mkdir()
    w=MainWindow(Runtime(tmp_path/'old',settings_path=prefs));h=w.library
    try:
        settle(h);h.use_directory(str(target));settle(h)
        h.service.save_track('保存后的赛道')
        assert h.runtime.root==target
    finally:w.close();h.close_service()
    selected,settings=select_data_directory(tmp_path,frozen=True)
    w=MainWindow(Runtime(selected,settings_path=settings));h=w.library
    try:
        settle(h)
        assert [t['name'] for t in h.service.overview()['tracks']]==['保存后的赛道']
    finally:w.close();h.close_service()


def test_failed_preference_save_retains_old_library(tmp_path,monkeypatch):
    import xhs_assistant.storage as storage
    from PySide6.QtWidgets import QMessageBox
    prefs=tmp_path/'settings.json';target=tmp_path/'new';target.mkdir()
    w=MainWindow(Runtime(tmp_path/'old',settings_path=prefs));h=w.library
    try:
        settle(h)
        monkeypatch.setattr(storage,'write_json',Mock(side_effect=OSError('cannot save settings')))
        warning=Mock();monkeypatch.setattr(QMessageBox,'warning',warning)
        h.use_directory(str(target));settle(h)
        assert h.runtime.root==tmp_path/'old'
        warning.assert_called_once()
        assert not prefs.exists()
        r=Runtime(target);r.close()  # Failed switch released the new directory lock.
    finally:w.close();h.close_service()
