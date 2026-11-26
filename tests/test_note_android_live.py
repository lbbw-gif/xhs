from pathlib import Path
import sqlite3

import pytest
from PIL import Image

from content_fixtures import reviewed
from test_image_processing import scene, submit, success_runner
from xhs_assistant.importers import ImageInput, sha
from xhs_assistant.note_android_live import DEFAULT_MOTION, NoteAndroidLive
from xhs_assistant.photo_location import PhotoLocation, save_anchor
from xhs_assistant.review import Review
from xhs_assistant.storage import write_json


@pytest.fixture
def render_stub(monkeypatch, tmp_path):
    executable = tmp_path / "offline.exe"
    executable.touch()
    presets = Path(__file__).resolve().parents[1] / "scripts/xiaomi_17_pro_camera_presets.json"
    monkeypatch.setattr("xhs_assistant.note_android_live.tool_paths", lambda: (executable, executable, presets))

    def render(self, row, staged, name, options, *_):
        (staged / name).write_text(row["adopted_version_id"] + options.motion, encoding="utf-8")

    monkeypatch.setattr(NoteAndroidLive, "_render", render)
    return render


def test_single_image_gate_reuse_and_corrupt_cache(scene, render_stub):
    _, library, _, processing, track, key, settings = scene
    service = NoteAndroidLive(library, key)
    with pytest.raises(ValueError, match="审核"):
        service.generate(track, DEFAULT_MOTION, lambda *_: None)
    jobs = submit(scene)
    with pytest.raises(ValueError, match="尚未完成去暗水印"):
        service.generate(track, DEFAULT_MOTION, lambda *_: None)
    assert not service.output.parent.exists()
    processing.run(jobs, settings, runner=success_runner)
    progress = []
    report = lambda *args: progress.append(args)
    assert service.generate(track, DEFAULT_MOTION, report) == (service.output, False, 1)
    assert service.generate(track, DEFAULT_MOTION, report) == (service.output, True, 1)
    assert progress == [(1, 1)]
    image, = service.output.iterdir()
    assert image.name == "01_MP.jpg"
    digest = sha(image)
    image.write_bytes(b"incomplete")
    assert service.generate(track, DEFAULT_MOTION, report) == (service.output, False, 1)
    assert sha(image) == digest


def test_location_change_requires_regeneration_and_failed_lookup_keeps_previous_batch(scene, render_stub, monkeypatch):
    _, library, production, processing, track, key, settings = scene
    jobs = submit(scene)
    processing.run(jobs, settings, runner=success_runner)
    service = NoteAndroidLive(library, key)
    versions = [slot['adopted_version_id'] for slot in production.detail(track, key)['slots']]
    service.generate(track, DEFAULT_MOTION, lambda *_: None)
    initial = service.saved_batch()
    anchor = PhotoLocation(120.16, 30.26, '浙江省杭州市')
    per_image = PhotoLocation(120.158, 30.262, '验证地址')
    save_anchor(library, track, key, anchor)
    assert not service.current_files(versions, verify=True)
    monkeypatch.setattr('xhs_assistant.note_android_live.read_config', lambda: {'web_key': 'stub'})
    looked_up = []

    def locate(*args):
        looked_up.append(args)
        if len(looked_up) == 1:
            raise ValueError('反查失败')
        return per_image

    def render(self, row, staged, name, options, *tools, location):
        assert location == per_image
        render_stub(self, row, staged, name, options, *tools)

    monkeypatch.setattr('xhs_assistant.note_android_live.locate_image', locate)
    monkeypatch.setattr(NoteAndroidLive, '_render', render)
    with pytest.raises(ValueError, match='反查失败'):
        service.generate(track, DEFAULT_MOTION, lambda *_: None)
    assert service.saved_batch() == initial
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 1)
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, True, 1)
    assert len(looked_up) == 2 and len(service.current_files(versions, verify=True)) == 1
    legacy = service.saved_batch()
    legacy['signature'].pop('gps_metadata')
    write_json(service.receipt, legacy)
    assert len(service.current_files(versions, verify=True)) == 1
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 1)
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, True, 1)
    assert len(looked_up) == 3


def test_order_failure_retry_and_version_change(scene, render_stub, monkeypatch, tmp_path):
    _, library, production, processing, track, key, settings = scene
    service = NoteAndroidLive(library, key)
    source = tmp_path / "second.png"
    Image.new("RGB", (30, 40), "red").save(source)
    reviewed(library, track, key)
    detail = production.detail(track, key)
    production.import_images(track, key, detail["draft"]["revision"], [ImageInput(str(source))])
    reviewed(library, track, key)
    detail = production.detail(track, key)
    slots = [slot["id"] for slot in detail["slots"]]
    jobs = processing.submit(track, key, detail["draft"]["revision"], slots, settings)
    processing.run(jobs, settings, runner=success_runner)

    def files():
        return {path.name: path.read_text(encoding="utf-8") for path in service.output.iterdir()}

    def reorder(order):
        revision = production.detail(track, key)["draft"]["revision"]
        production.reorder(track, key, revision, order)

    reorder(slots[::-1])
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 2)
    old = files()
    detail = production.detail(track, key)
    versions = {slot["id"]: slot["adopted_version_id"] for slot in detail["slots"]}
    review = Review(library)
    approval = review.approve(track, key, review.preview(track, key)["snapshot"], live_motion=DEFAULT_MOTION)
    assert old == {"01_MP.jpg": versions[slots[1]] + DEFAULT_MOTION,
                   "02_MP.jpg": versions[slots[0]] + DEFAULT_MOTION}
    original_submit = library.db.submit
    with monkeypatch.context() as patch:
        def fail_commit(work):
            def rollback(c):
                work(c)
                raise sqlite3.OperationalError("fixture commit failure")
            return original_submit(rollback)

        patch.setattr(library.db, "submit", fail_commit)
        with pytest.raises(sqlite3.OperationalError, match="fixture commit failure"):
            production.reorder(track, key, detail["draft"]["revision"], slots)
    assert production.detail(track, key)["draft"]["revision"] == detail["draft"]["revision"]
    assert service.current_files([versions[s] for s in slots[::-1]], verify=True)
    assert [record["id"] for record in review.available(track)] == [approval]
    assert files() == old

    with monkeypatch.context() as patch:
        def fail_save(*_):
            raise OSError("fixture disk error")

        patch.setattr(NoteAndroidLive, "_publish", fail_save)
        reorder(slots)
        assert production.detail(track, key)["draft"]["revision"] == detail["draft"]["revision"] + 1
        assert service.saved_motion([versions[s] for s in slots]) == DEFAULT_MOTION
        assert files() == old
    assert service.generate(track, DEFAULT_MOTION, lambda *_: pytest.fail("unexpected render")) == (service.output, True, 2)
    reorder(slots[::-1])
    assert files() == old

    with monkeypatch.context() as patch:
        def fail_second(self, row, staged, name, *args):
            assert files() == old
            if name == "02_MP.jpg":
                raise OSError("fixture failure")
            render_stub(self, row, staged, name, *args)

        patch.setattr(NoteAndroidLive, "_render", fail_second)
        with pytest.raises(ValueError, match="第 2 张.*fixture failure"):
            service.generate(track, "缓慢缩小", lambda *_: None)
        assert files() == old

    def change_mid_batch(number, _):
        assert files() == old
        if number == 2:
            reorder(slots)

    with pytest.raises(ValueError, match="版本或顺序已变化"):
        service.generate(track, "缓慢缩小", change_mid_batch)
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, True, 2)
    assert files() == {"01_MP.jpg": old["02_MP.jpg"], "02_MP.jpg": old["01_MP.jpg"]}
    assert not service.legacy_output.parent.exists()

    # An older EXE reordered the draft but left the original numbering in the cache.
    with monkeypatch.context() as patch:
        patch.setattr(NoteAndroidLive, "reorder_cached", lambda *args, **kwargs: False)
        reorder(slots[::-1])
    # The app exited after moving the staged files into place, before swapping the receipt.
    service.output.rename(service.backup)
    service.output.mkdir()
    for name, content in old.items():
        (service.output / name).write_text(content, encoding="utf-8")
    assert service.generate(track, DEFAULT_MOTION, lambda *_: pytest.fail("unexpected render")) == (service.output, True, 2)
    assert files() == old
    assert not service.backup.exists()
    reorder(slots)

    current = files()
    def change_version(number, _):
        if number == 2:
            detail = production.detail(track, key)
            jobs = processing.submit(track, key, detail["draft"]["revision"], slots[:1], settings)
            processing.run(jobs, settings, runner=success_runner)

    with pytest.raises(ValueError, match="版本或顺序已变化"):
        service.generate(track, "缓慢缩小", change_version)
    assert files() == current
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 2)
    assert files()["01_MP.jpg"] != current["01_MP.jpg"]
