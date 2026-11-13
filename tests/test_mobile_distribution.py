from pathlib import Path

import pytest

from content_fixtures import live_ready
from test_image_processing import scene, submit, success_runner
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.mobile_distribution import MobileDistribution
from xhs_assistant.note_android_live import NoteAndroidLive
from xhs_assistant.review import Review


def test_add_account_creates_and_selects_local_folder(scene, monkeypatch):
    from test_production_ui import APP
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QPushButton
    from xhs_assistant.mobile_distribution_ui import MobileAccountsWidget

    _, library, *_ = scene
    distribution = MobileDistribution(library)
    names = iter(['Sylux', '耳饰:/店?', '耳饰店', 'NUL.txt', '...'])
    monkeypatch.setattr(QInputDialog, 'getText', lambda *a, **kw: (next(names), True))

    def unexpected_picker(*args):
        pytest.fail('Adding an account should not require a folder picker')

    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', unexpected_picker)
    dialog = MobileAccountsWidget(None, distribution)
    add = next(b for b in dialog.findChildren(QPushButton) if b.text() == '添加账号')
    root = library.root.resolve() / '手机分发'
    for display, folder in [('Sylux', 'Sylux'), ('耳饰:/店?', '耳饰店'),
                            ('耳饰店', '耳饰店 (2)'), ('NUL.txt', '_NUL.txt'), ('...', '账号')]:
        add.click()
        selected = dialog.selected()
        assert selected['name'] == display and Path(selected['folder']) == root / folder
        assert (root / folder).is_dir()
    original = dialog.selected()
    renamed = distribution.save_account('新账号名', identity=original['id'])
    assert renamed['folder'] == original['folder']
    distribution.remove_account(renamed['id'])
    assert Path(renamed['folder']).is_dir()
    dialog.close()


def test_selected_accounts_versioning_retry_and_integrity(scene, tmp_path, monkeypatch):
    _, library, production, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key)
    distribution = MobileDistribution(library)
    roots = [tmp_path / name for name in ('手机 A', '手机 B', '手机 C')]
    for root in roots:
        root.mkdir()
    a, b, c = [distribution.save_account(root.name, str(root)) for root in roots]
    nested = roots[0] / 'nested'
    nested.mkdir()
    with pytest.raises(ValueError, match='重叠'):
        distribution.save_account('另一个账号', str(nested))
    nested.rmdir()
    motion = '缓慢放大'
    context = (track, key, motion)
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*context, [a])

    def confirm(selected_motion):
        snapshot = Review(library).preview(track, key)['snapshot']
        Review(library).finish(track, key, snapshot['image_revision'], snapshot['copy_revision'],
                               live_motion=selected_motion)

    confirm(motion)
    assert distribution.ready(*context)
    assert all(not list(root.iterdir()) for root in roots)
    assert not library.query('SELECT * FROM publication_queue')

    writer = MobileDistribution._write_note
    with monkeypatch.context() as patch:
        def fail_one(folder, *args):
            if folder == roots[1]:
                raise OSError('fixture failure')
            return writer(folder, *args)
        patch.setattr(MobileDistribution, '_write_note', staticmethod(fail_one))
        first, second = distribution.distribute(*context, [a, b])
    assert [first['state'], second['state']] == ['written', 'failed']
    assert not list(roots[1].iterdir()) and not list(roots[2].iterdir())
    existing, retry = distribution.distribute(*context, [a, b])
    assert [existing['state'], retry['state']] == ['existing', 'written']
    assert distribution.account_status(*context)[a['id']]['state'] == 'existing'
    sent = Path(first['path'])
    assert (sent/'01_MP.jpg').read_bytes() == (output/'01_MP.jpg').read_bytes()
    assert '标题' in (sent/'发布文案.txt').read_text(encoding='utf-8-sig')
    assert not list(tmp_path.glob('.xhs-dispatch-*'))

    live_ready(library, track, key, '缓慢缩小')
    new_context = (track, key, '缓慢缩小')
    assert not distribution.ready(*new_context)
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*new_context, [c])
    confirm('缓慢缩小')
    assert distribution.distribute(*new_context, [a])[0]['path'] != first['path']
    assert sent.is_dir()
    (output/'01_MP.jpg').write_bytes(b'damaged')
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*new_context, [c])
    Copywriting(library).save(track, key, 1, {'title': '修改后的标题'})
    assert not distribution.ready(*new_context)
    assert not list(roots[2].iterdir())


def test_reuses_legacy_live_files_without_writing_to_legacy_directory(scene):
    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    live = NoteAndroidLive(library, key)
    files = live_ready(library, track, key)
    live.legacy_output.parent.mkdir()
    files.rename(live.legacy_output)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    assert not live.output.exists()
    assert MobileDistribution(library).ready(track, key, '缓慢放大')
