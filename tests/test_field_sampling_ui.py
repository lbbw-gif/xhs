from PySide6.QtWidgets import QMenu
from test_library_ui import APP, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from test_library_editing import seed


def test_library_field_buttons_persist_without_editing_original(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library
    try:
        settle(host);track,note,original=seed(host.service)
        host.refresh_all(track);settle(host)
        host.note_list.setCurrentRow(0);settle(host)
        host.sampling_buttons['title'].click();settle(host)
        assert host.note_title.text()==original['title']
        assert host.sampling_labels['title'].text()=='已移出随机池'
        assert host.sampling_buttons['title'].text()=='恢复随机'
        assert host.sampling_labels['body'].text()=='参与随机'
        host.refresh();settle(host);host.note_list.setCurrentRow(0);settle(host)
        assert host.sampling_buttons['title'].text()=='恢复随机'
        host.sampling_buttons['body'].click();settle(host)
        host.sampling_buttons['title'].click();settle(host)
        assert host.sampling_labels['title'].text()=='参与随机'
        assert host.sampling_labels['body'].text()=='已移出随机池'
        assert host.service.note_versions(note)==[original]
        host.note_list.setCurrentRow(-1);APP.processEvents()
        assert not any(b.isEnabled() for b in host.sampling_buttons.values())
    finally:
        settle(host);window.close();host.close_service()
