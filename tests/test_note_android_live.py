from pathlib import Path

import pytest
from PIL import Image

from content_fixtures import reviewed
from test_image_processing import scene, submit, success_runner
from xhs_assistant.importers import ImageInput, sha
from xhs_assistant.note_android_live import DEFAULT_MOTION, NoteAndroidLive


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
        reviewed(library, track, key)

    reorder(slots[::-1])
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 2)
    old = files()
    detail = production.detail(track, key)
    versions = {slot["id"]: slot["adopted_version_id"] for slot in detail["slots"]}
    assert old == {"01_MP.jpg": versions[slots[1]] + DEFAULT_MOTION,
                   "02_MP.jpg": versions[slots[0]] + DEFAULT_MOTION}
    reorder(slots)
    with monkeypatch.context() as patch:
        def fail_second(self, row, staged, name, *args):
            assert files() == old
            if name == "02_MP.jpg":
                raise OSError("fixture failure")
            render_stub(self, row, staged, name, *args)

        patch.setattr(NoteAndroidLive, "_render", fail_second)
        with pytest.raises(ValueError, match="第 2 张.*fixture failure"):
            service.generate(track, DEFAULT_MOTION, lambda *_: None)
        assert files() == old

    def change_mid_batch(number, _):
        assert files() == old
        if number == 2:
            reorder(slots[::-1])

    with pytest.raises(ValueError, match="版本或顺序已变化"):
        service.generate(track, "缓慢缩小", change_mid_batch)
    assert files() == old
    reorder(slots)
    assert service.generate(track, DEFAULT_MOTION, lambda *_: None) == (service.output, False, 2)
    assert files() == {"01_MP.jpg": old["02_MP.jpg"], "02_MP.jpg": old["01_MP.jpg"]}
    assert not service.legacy_output.parent.exists()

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
