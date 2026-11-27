"""Generate a verified, separately synchronized Motion Photo batch for a note."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile, rmtree
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from uuid import uuid4

from .android_motion import BatchOptions, _ffmpeg, _prepare_clip, split_motion_photo, without_motion_index, write_motion_photo
from .android_photo_metadata import GPS_TAGS, PRESET_TAGS, _read, load_camera_presets, prepare_metadata
from .content_audits import media, require
from .library import sha
from .local_live import DURATION, MOTIONS
from .photo_location import locate_image, note_anchor, read_config
from .storage import program_dir, write_json

DEFAULT_MOTION = "缓慢放大"
PHOTO_TAGS = tuple(f"-EXIF:{tag}" for tag in (*PRESET_TAGS, "ImageUniqueID")) + ("-XMP-xmp:ModifyDate",)
_generation = Lock()
LIVE_PROFILES = ("universal", "huawei")
HARDWARE_TAGS = PRESET_TAGS[:6]
HUAWEI_PRESETS = "honor_rea_an00_camera_presets.json"
GPS_METADATA_VERSION = 2


def normalize_camera_presets(presets):
    """Ensure 20 presets and normalize hardware lens tags to the dominant lens."""
    if len(presets) != 20:
        raise ValueError("对应机型的拍摄预设须包含 20 组。")
    # The most frequent sampled lens configuration represents this device.
    configurations = Counter(tuple(row[tag] for tag in HARDWARE_TAGS) for row in presets)
    hardware = dict(zip(HARDWARE_TAGS, configurations.most_common(1)[0][0]))
    return tuple({**row, **hardware} for row in presets)


def image_signature(snapshot):
    return [[row["id"], row["adopted_version_id"], row["sha256"]] for row in snapshot]


def assigned_profile(key):
    return LIVE_PROFILES[sha256(key.encode("ascii")).digest()[0] % len(LIVE_PROFILES)]


def batch_profile(batch):
    signature = batch.get("signature")
    return signature.get("profile") if isinstance(signature, dict) else None


def tool_paths():
    if getattr(sys, "frozen", False):
        root = Path(sys._MEIPASS)
        return (root / "media-tools" / "ffmpeg.exe", root / "exiftool" / "exiftool.exe",
                root / "presets" / "xiaomi_17_pro_camera_presets.json")
    root = program_dir()
    return (root / "build/ffmpeg-9.0.2/media-tools/ffmpeg.exe",
            root / "build/exiftool-13.63/package/bin/exiftool.exe",
            root / "scripts/xiaomi_17_pro_camera_presets.json")


class NoteAndroidLive:
    def __init__(self, library, key):
        self.library = library
        if not key or not key.isascii() or not key.replace("-", "").replace("_", "").isalnum():
            raise ValueError("笔记 ID 无效。")
        self.work = library.root / "cache" / "android-live" / key
        self.output = self.work / "成品"
        self.legacy_output = library.root / "安卓实况" / key
        self.receipt = self.work / "batch.json"
        self.backup = self.work / "previous"
        self.key = key

    def _snapshot(self, c, track):
        if not c.execute("SELECT 1 FROM drafts WHERE id=? AND track_id=?", (self.key, track)).fetchone():
            raise ValueError("任务不属于当前赛道。")
        require(c, self.key, self.library.root, clean=True)
        if c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')",
                     (self.key,)).fetchone():
            raise ValueError("图片仍在处理，请等待处理结束后再生成。")
        return media(c, self.key)

    def saved_batch(self):
        try:
            saved = json.loads(self.receipt.read_text(encoding="utf-8"))
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def saved_motion(self, versions):
        signature = self.saved_batch().get("signature")
        if not isinstance(signature, dict) or signature.get("motion") not in MOTIONS:
            return None
        images = signature.get("images")
        if (not versions or not isinstance(images, list) or len(images) != len(versions)
                or any(not isinstance(row, list) or len(row) != 3 for row in images)):
            return None
        saved_versions = [row[1] for row in images]
        if all(version and version in saved_versions for version in versions):
            return signature["motion"]
        return None

    def current_files(self, versions, motion=None, *, verify=False, connection=None, check_location=True):
        saved = self.saved_batch()
        signature = saved.get("signature")
        if not versions or not isinstance(signature, dict) or signature.get("format") != 1:
            return ()
        if batch_profile(saved) not in (None, *LIVE_PROFILES):
            return ()
        if signature.get("motion") not in MOTIONS or (motion and signature["motion"] != motion):
            return ()
        if check_location and signature.get("location") != note_anchor(self.library, self.key, connection):
            return ()
        images = signature.get("images")
        if not isinstance(images, list) or any(not isinstance(row, list) or len(row) != 3 for row in images):
            return ()
        if tuple(row[1] for row in images) != tuple(versions):
            return ()
        names = [f"{number:02d}_MP.jpg" for number in range(1, len(versions) + 1)]
        output = self.existing_output()
        files = tuple(output / name for name in names)
        if not all(path.is_file() for path in files):
            return ()
        if verify and not self._reusable(saved, signature, names, output):
            return ()
        return files

    def export_jpeg(self, track, motion, destination):
        """Export still covers with the exact same reviewed location as the Live files."""
        with self.library.lock:
            snapshot = self.library.db.submit(lambda c: self._snapshot(c, track)).result()
            versions = [row['adopted_version_id'] for row in snapshot]
            files = self.current_files(versions, motion, verify=True)
            if not files:
                raise ValueError('请先生成当前笔记的安卓 Live 并核对成品。')
            hashes = self.saved_batch()['files']
            with TemporaryDirectory(prefix='jpg-', dir=destination) as temporary:
                staged = Path(temporary) / 'jpg'
                staged.mkdir()
                for number, file in enumerate(files, 1):
                    data = file.read_bytes()
                    if sha256(data).hexdigest() != hashes[file.name]:
                        raise ValueError('成稿图片已变化，请重新核对。')
                    cover, _ = split_motion_photo(data)
                    (staged / f'{number:02d}.jpg').write_bytes(without_motion_index(cover))
                target = Path(destination) / f'成稿JPG-{uuid4().hex[:8]}'
                staged.rename(target)
        return target

    def existing_output(self):
        return self.output if self.output.is_dir() or not self.legacy_output.is_dir() else self.legacy_output

    def _reusable(self, saved, signature, names, output):
        hashes = saved.get("files")
        if saved.get("signature") != signature or not isinstance(hashes, dict) or set(hashes) != set(names):
            return False
        try:
            return {path.name for path in output.iterdir()} == set(names) and all(
                sha(output / name) == hashes[name] for name in names
            )
        except OSError:
            return False

    def _restore_interrupted_swap(self):
        if not self.backup.exists():
            return
        if not self.output.exists():
            self.backup.rename(self.output)
            return
        saved = self.saved_batch()
        hashes = saved.get("files")
        signature = saved.get("signature")
        # The receipt is replaced last. If it still describes the previous
        # batch, restore that batch before trying the committed order again.
        if (isinstance(hashes, dict) and self._reusable(saved, signature, hashes, self.backup)
                and not self._reusable(saved, signature, hashes, self.output)):
            rmtree(self.output)
            self.backup.rename(self.output)
        else:
            rmtree(self.backup)

    def _publish(self, staged, receipt):
        self.output.parent.mkdir(exist_ok=True)
        if self.output.exists():
            self.output.rename(self.backup)
        try:
            staged.rename(self.output)
            try:
                write_json(self.receipt, receipt)
            except OSError:
                self.output.rename(staged)
                raise
        except OSError:
            if self.backup.exists() and not self.output.exists():
                self.backup.rename(self.output)
            raise
        if self.backup.exists():
            rmtree(self.backup, ignore_errors=True)

    def reorder_cached(self, snapshot, *, motion=None):
        """Renumber verified Live files by image identity. The caller holds the library lock."""
        self._restore_interrupted_swap()
        saved = self.saved_batch()
        signature = saved.get("signature")
        if (not isinstance(signature, dict) or signature.get("format") != 1
                or batch_profile(saved) not in (None, *LIVE_PROFILES)
                or signature.get("motion") not in MOTIONS
                or (motion is not None and signature["motion"] != motion)):
            return False
        previous = signature.get("images")
        ordered = image_signature(snapshot)
        if (not isinstance(previous, list) or previous == ordered or len(previous) != len(ordered)
                or any(image not in previous for image in ordered)):
            return False
        names = [f"{i:02d}_MP.jpg" for i in range(1, len(ordered) + 1)]
        output = self.existing_output()
        if not self._reusable(saved, signature, names, output):
            return False
        with TemporaryDirectory(prefix="reorder-", dir=self.work) as temp:
            staged = Path(temp) / "output"
            staged.mkdir()
            hashes = {}
            for image, name in zip(ordered, names):
                prior_name = names[previous.index(image)]
                copyfile(output / prior_name, staged / name)
                hashes[name] = saved["files"][prior_name]
                if sha(staged / name) != hashes[name]:
                    raise ValueError("安卓 Live 文件发生变化，无法复用，请重新核对。")
            self._publish(staged, dict(signature={**signature, "images": ordered}, files=hashes))
        return True

    def generate(self, track, motion, progress):
        if motion not in MOTIONS:
            raise ValueError("请选择镜头动效。")
        if not _generation.acquire(blocking=False):
            raise ValueError("已有安卓 Live 正在生成，请等待完成。")
        try:
            return self._generate(track, motion, progress)
        finally:
            _generation.release()

    def _generate(self, track, motion, progress):
        with self.library.lock:
            snapshot = self.library.db.submit(lambda c: self._snapshot(c, track)).result()
            anchor = note_anchor(self.library, self.key)
            location_signature = {} if anchor is None else dict(location=anchor, gps_metadata=GPS_METADATA_VERSION)
            self._restore_interrupted_swap()
            saved_signature = self.saved_batch().get('signature')
            if (isinstance(saved_signature, dict) and saved_signature.get('location') == anchor
                    and all(saved_signature.get(key) == value for key, value in location_signature.items())
                    and self.reorder_cached(snapshot, motion=motion)):
                return self.output, True, len(snapshot)
        self.work.mkdir(parents=True, exist_ok=True)
        ffmpeg, exiftool, presets_path = tool_paths()
        profile = assigned_profile(self.key)
        if profile == "huawei":
            presets_path = presets_path.with_name(HUAWEI_PRESETS)
        if not presets_path.is_file():
            raise ValueError("拍摄预设缺失，请检查程序目录。")
        names = [f"{i:02d}_MP.jpg" for i in range(1, len(snapshot) + 1)]
        signature = dict(
            format=1, profile=profile, motion=motion, presets=sha(presets_path),
            images=image_signature(snapshot),
            **location_signature,
        )
        previous_output = self.existing_output()
        reused = self._reusable(self.saved_batch(), signature, names, previous_output)
        if not reused and not (ffmpeg.is_file() and exiftool.is_file()):
            raise ValueError("FFmpeg 或 ExifTool 缺失，请检查程序目录。")
        presets = normalize_camera_presets(load_camera_presets(presets_path))
        options = BatchOptions("image", DURATION, motion, (profile,), camera_presets=presets)
        with TemporaryDirectory(prefix="batch-", dir=self.work) as temp:
            staged = Path(temp) / "output"
            if not reused:
                staged.mkdir()
                web_key = read_config()['web_key'] if anchor is not None else None
                for number, (row, name) in enumerate(zip(snapshot, names), 1):
                    progress(number, len(names))
                    try:
                        if anchor is None:
                            self._render(row, staged, name, options, ffmpeg, exiftool)
                        else:
                            location = locate_image(anchor, self.key, row, web_key)
                            self._render(row, staged, name, options, ffmpeg, exiftool, location=location)
                    except Exception as exc:
                        raise ValueError(f"第 {number} 张（{name}）：{exc}") from exc
                receipt = dict(signature=signature, files={name: sha(staged / name) for name in names})

            def finish(c):
                # Serialize the final approval/version check and swap with database writers.
                c.execute("BEGIN IMMEDIATE")
                try:
                    current = self._snapshot(c, track)
                except (ValueError, OSError) as exc:
                    raise ValueError(f"当前审核或图片已变化，本批结果未同步。{exc}") from exc
                if current != snapshot:
                    raise ValueError("当前图片版本或顺序已变化，本批结果未同步。")
                if note_anchor(self.library, self.key, c) != anchor:
                    raise ValueError("当前笔记位置已变化，本批结果未同步。")
                if not reused:
                    self._publish(staged, receipt)

            with self.library.lock:
                self.library.db.submit(finish).result()
        return previous_output if reused else self.output, reused, len(names)

    def _render(self, row, staged, name, options, ffmpeg, exiftool, *, location=None):
        location_time = datetime.now(timezone.utc) if location is not None else None
        source = self.library.root / row["path"]
        stop = Event()
        with TemporaryDirectory(prefix="photo-", dir=staged.parent) as temp:
            folder = Path(temp)
            # Encode from a verified local copy so external changes cannot enter the batch.
            source_copy = folder / f"input{source.suffix}"
            source_copy.write_bytes(source.read_bytes())
            if sha(source_copy) != row["sha256"]:
                raise ValueError("图片文件已变化，请重新核对。")
            cover, video, _ = _prepare_clip(source_copy, folder, options, ffmpeg, stop, DURATION, False)
            prepare_metadata(exiftool, source_copy, cover, preserve=True, presets=options.camera_presets,
                             location=location, location_time=location_time)
            path = staged / name
            write_motion_photo(staged, name.removesuffix("_MP.jpg"), options.profiles[0], cover.read_bytes(),
                               video, DURATION, None)
            tags = PHOTO_TAGS + tuple(f'-GPS:{tag}' for tag in GPS_TAGS) if location is not None else PHOTO_TAGS
            expected = _read(exiftool, folder, cover.name, tags)
            actual = _read(exiftool, folder, str(path), tags)
            if expected != actual or len(actual) != len(tags):
                raise ValueError("成品照片元数据回读不一致。")
            embedded = folder / "embedded.mp4"
            _, packed_video = split_motion_photo(path.read_bytes())
            embedded.write_bytes(packed_video)
            _ffmpeg(ffmpeg, ["-loglevel", "error", "-xerror", "-i", str(embedded),
                             "-map", "0:v:0", "-f", "null", "-"], stop)
