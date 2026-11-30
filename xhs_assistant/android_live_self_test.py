"""End-to-end check using generated images and an isolated application database."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import build_opener, ProxyHandler

from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer

from .android_motion import split_motion_photo
from .content_progress import ContentProgress
from .image_processing import ImageProcessing, default_settings
from .importers import Candidate, ImageInput, sha
from .note_android_live import DEFAULT_MOTION, NoteAndroidLive, tool_paths
from .mobile_distribution import MobileDistribution
from .production import Production
from .publication_plan import PublicationPlan
from .review import Review


def check_playback(output, paths):
    from .live_preview_ui import LivePreview

    preview = LivePreview()
    preview.resize(850, 620)
    preview.refresh(output, paths, True)
    preview.show()
    loop = QEventLoop()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    frames = []

    def frame_ready(frame):
        if frame.isValid():
            frames.append(preview.player.position())
            if len(frames) >= 3:
                loop.quit()

    preview.video.videoSink().videoFrameChanged.connect(frame_ready)
    try:
        preview.gallery.setCurrentRow(1)
        preview.toggle_playback()
        timeout.start(6000)
        loop.exec()
        if len(frames) < 3 or preview.canvas.currentWidget() != preview.video:
            raise ValueError('安卓实况预览未收到足够的视频帧。' + preview.player.errorString())
        preview.toggle_playback()
        if preview.canvas.currentWidget() != preview.still or preview.clip is not None:
            raise ValueError('停止播放后未返回实况封面。')
        return len(frames)
    finally:
        timeout.stop()
        preview.close()


def run(library):
    production = Production(library)
    processing = ImageProcessing(library)
    approvals = ContentProgress(library)
    review = Review(library)
    track = library.save_track("安卓实况自检")
    product = library.save_product(track, "1")
    files = []
    with TemporaryDirectory(prefix="样本-", dir=library.root) as directory:
        for index, color in enumerate(("red", "green", "purple"), 1):
            file = Path(directory) / f"原图{index}.jpg"
            Image.new("RGB", (120, 160), color).save(file)
            files.append(ImageInput(str(file)))
        library.import_items(track, [Candidate("note", "live", "实况自检", "隔离样本",
                                              images=files, source_key="live", fingerprint="live")])
        key, = production.create_plan(production.preview(track, product, "boost", None, 1))
        detail = production.detail(track, key)
        slots = [slot["id"] for slot in detail["slots"]]
        production.import_images(track, key, detail["draft"]["revision"], files, slots)
        detail = production.detail(track, key)
        revision = detail["draft"]["revision"]
        approvals.confirm(track, key, "copy", 1)
        approvals.confirm(track, key, "image", revision)
        settings = {**default_settings(), "executable": str(tool_paths()[0])}
        jobs = processing.submit(track, key, revision, slots, settings)

        def synthetic_cleanup(exe, requests, directory, event, **kwargs):
            for number, request in enumerate(requests):
                path = Path(request["output_dir"]) / "done.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (120, 160), ("blue", "yellow", "orange")[number]).save(path)
                event({"event": "complete", "task_id": request["task_id"], "result": {
                    "task_status": "succeeded", "mode": "ctrlregen", "output_path": str(path),
                }})

        processing.run(jobs, settings, runner=synthetic_cleanup)
        snapshot = review.preview(track, key)["snapshot"]
        review.approve(track, key, snapshot)
        PublicationPlan(library).add(track, [key])
        before = library.query("SELECT * FROM publication_queue")
        assets = {row["path"]: row["sha256"] for row in library.query("SELECT path,sha256 FROM assets")}
        service = NoteAndroidLive(library, key)
        output, reused, count = service.generate(track, DEFAULT_MOTION, lambda *_: None)
        if reused or count != len(files) or review.preview(track, key)["snapshot"] != snapshot:
            raise ValueError("安卓实况自检的图片数量或成稿快照不一致。")
        if library.query("SELECT * FROM publication_queue") != before or not all(
                sha(library.root / path) == digest for path, digest in assets.items()):
            raise ValueError("安卓实况自检发现发布清单或素材已变化。")
        if service.generate(track, DEFAULT_MOTION, lambda *_: None) != (output, True, count):
            raise ValueError("安卓实况自检未复用已验证成品。")
        paths = service.current_files([row["version_id"] for row in snapshot["images"]],
                                      DEFAULT_MOTION, verify=True)
        if len(paths) != count:
            raise ValueError("安卓实况自检未通过成稿门禁。")
        distribution = MobileDistribution(library)
        folder = library.root / '手机分发' / '隔离账号'
        folder.mkdir(parents=True)
        account = distribution.save_account('隔离账号', str(folder))
        distribution.set_live_format(account['id'], 'huawei')
        account, = distribution.accounts()
        if distribution.ready(track, key, DEFAULT_MOTION) or list(folder.iterdir()):
            raise ValueError('未确认的 Live 批次进入了分发流程。')
        review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'],
                      live_motion=DEFAULT_MOTION)
        if list(folder.iterdir()):
            raise ValueError('确认成稿时自动写入了同步目录。')
        delivered, = distribution.distribute(track, key, DEFAULT_MOTION, [account])
        if delivered['state'] != 'written' or {p.name for p in Path(delivered['path']).iterdir()} != {
                *(path.name for path in paths), '发布文案.txt'}:
            raise ValueError('手机分发自检写入失败。' + delivered.get('error', ''))
        if (Path(delivered['path']) / '发布文案.txt').read_text(encoding='utf-8-sig').splitlines()[-1] != '1':
            raise ValueError('分发商品 ID 与绑定商品不一致。')
        distributed = [Path(delivered['path']) / path.name for path in paths]
        for source, target in zip(paths, distributed):
            contents = target.read_bytes()
            cover, video = split_motion_photo(contents)
            if contents[-60:-40].strip() != b'v2_f15' or video != split_motion_photo(source.read_bytes())[1]:
                raise ValueError('分发图片缺少华为封装或与原实况视频不一致。')
            with Image.open(BytesIO(cover)) as image:
                exif = image.getexif()
                if (exif.get(271), exif.get(272)) != ('HONOR', 'REA-AN00'):
                    raise ValueError('分发图片未采用华为／荣耀机型拍摄预设。')
        pickup_check = check_pickup(distribution, (track, key, DEFAULT_MOTION), account, distributed)
        return {"output": str(output), "count": count, "receipt": service.saved_batch(),
                "preview_frames": check_playback(output, paths), "mobile_delivery": delivered,
                "mobile_pickup": pickup_check}


def check_pickup(distribution, context, account, source):
    from .mobile_pickup import PickupServer
    from .mobile_pickup_ui import pickup_qr

    pickup = distribution.prepare_pickup(*context, account)
    origin = None
    try:
        origin = PickupServer(
            pickup, lambda: distribution.pickup_current(pickup),
            dispatch_counts=distribution.today_account_dispatch_counts,
        )
        url = f'http://127.0.0.1:{origin.port}{origin.prefix}'
        qr = pickup_qr(url)
        opener = build_opener(ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{origin.port}{origin.probe_path}', timeout=4) as probe:
            if probe.read() != origin.probe_value:
                raise ValueError('扫码领取的隧道探测响应不一致。')
        with opener.open(url, timeout=4) as page:
            if qr.isNull() or '一键下载全部' not in page.read().decode('utf-8'):
                raise ValueError('扫码领取页或二维码生成失败。')
        for index, path in enumerate(source, 1):
            with opener.open(url + f'download/{index}', timeout=4) as response:
                if response.read() != path.read_bytes():
                    raise ValueError('扫码领取的文件字节不一致。')
        return {'images': len(source), 'tunnel_probe_verified': True, 'qr_generated': True}
    finally:
        if origin is not None:
            origin.close()
        pickup.close()
