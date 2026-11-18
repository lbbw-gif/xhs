"""Android Motion Photo containers and offline batch generation."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import json
import re
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import time_ns
from uuid import uuid4
from xml.etree import ElementTree as ET

from PySide6.QtGui import QImageReader

from .android_photo_metadata import prepare_metadata
from .local_live import FPS, _box, _boxes, camera_filter


FORMATS = {
    "universal": "安卓通用",
    "huawei": "华为（鸿蒙）／荣耀",
    "oplus": "OPPO 增强",
    "vivo": "vivo 双文件",
    "samsung": "三星",
    "oppo": "OPPO 基础",
    "legacy": "旧版 Google",
}
IMAGE_EXTENSIONS = frozenset((".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"))
VIDEO_EXTENSIONS = frozenset((".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"))
TAIL_MOOV_FORMATS = frozenset(("oppo", "oplus", "legacy"))
XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\0"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
CAMERA = "{http://ns.google.com/photos/1.0/camera/}"
CONTAINER = "{http://ns.google.com/photos/1.0/container/}"
ITEM = "{http://ns.google.com/photos/1.0/container/item/}"
OPLUS = "{http://ns.oplus.com/photos/1.0/camera/}"


def _xmp_segment(jpeg):
    offset = 2
    while offset + 4 <= len(jpeg) and jpeg[offset] == 255:
        marker = jpeg[offset + 1]
        if marker in {0xDA, 0xD9}:
            break
        end = offset + 2 + unpack_from(">H", jpeg, offset + 2)[0]
        if end <= offset + 3 or end > len(jpeg):
            raise ValueError("JPEG 元数据段大小无效")
        if marker == 0xE1 and jpeg.startswith(XMP_HEADER, offset + 4):
            return offset, end, jpeg[offset + 4 + len(XMP_HEADER):end]
        offset = end
    return None


def split_motion_photo(data):
    """Extract the JPEG cover and MP4 from a confirmed Android or Huawei Live."""
    if data[-60:-40].strip() == b'v2_f15' and data[-20:].startswith(b'LIVE_'):
        try:
            length = int(data[-15:].strip()) - 20
        except ValueError as exc:
            raise ValueError("华为实况尾标无效。") from exc
        if not 8 <= length < len(data) - 60:
            raise ValueError("华为实况尾标无效。")
        cover, video = data[:-length - 60], data[-length - 60:-60]
        if not cover.endswith(b'\xff\xd9') or video[4:8] != b'ftyp':
            raise ValueError("华为实况视频索引无效。")
        return cover, video
    segment = _xmp_segment(data)
    if segment is None:
        raise ValueError("成品缺少实况 XMP。")
    try:
        packet = ET.fromstring(segment[2])
        length = next((int(item.get(ITEM + 'Length', '0')) for item in packet.iter(CONTAINER + 'Item')
                       if item.get(ITEM + 'Semantic') == 'MotionPhoto'), 0)
    except (ET.ParseError, ValueError) as exc:
        raise ValueError("成品中的视频索引无效。") from exc
    if not 8 <= length < len(data):
        raise ValueError("成品中的视频索引无效。")
    cover, video = data[:-length], data[-length:]
    if not cover.endswith(b'\xff\xd9') or video[4:8] != b'ftyp':
        raise ValueError("成品中的视频索引无效。")
    return cover, video


def _app1(jpeg, payload):
    if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
        raise ValueError("静态封面不是完整的 JPEG")
    if len(payload) > 65533:
        raise ValueError("封面 XMP 超出 JPEG 元数据段大小")
    return jpeg[:2] + b"\xff\xe1" + pack(">H", len(payload) + 2) + payload + jpeg[2:]


def without_motion_index(cover):
    """Remove the Google video index before appending a vendor-specific trailer."""
    segment = _xmp_segment(cover)
    if segment is None:
        return cover
    start, end, raw = segment
    packet = ET.fromstring(raw)
    rdf = packet.find(f".//{RDF}RDF")
    if rdf is None:
        return cover
    for description in list(rdf):
        if f"{CAMERA}MotionPhoto" in description.attrib:
            rdf.remove(description)
    jpeg = cover[:start] + cover[end:]
    return _app1(jpeg, XMP_HEADER + ET.tostring(packet, encoding='utf-8')) if len(rdf) else jpeg


def _with_xmp(jpeg, profile, length, timestamp, padding=0, video_length=None):
    camera_ns = "http://ns.google.com/photos/1.0/camera/"
    namespaces = f'xmlns:GCamera="{camera_ns}"'
    if profile == "legacy":
        attributes = (f'GCamera:MicroVideo="1" GCamera:MicroVideoVersion="1" '
                      f'GCamera:MicroVideoOffset="{length}" '
                      f'GCamera:MicroVideoPresentationTimestampUs="{timestamp}"')
        directory = ""
    else:
        namespaces += (' xmlns:Container="http://ns.google.com/photos/1.0/container/"'
                       ' xmlns:Item="http://ns.google.com/photos/1.0/container/item/"')
        attributes = (f'GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1" '
                      f'GCamera:MotionPhotoPresentationTimestampUs="{timestamp}"')
        if profile in {"oppo", "oplus"}:
            namespaces += ' xmlns:OpCamera="http://ns.oplus.com/photos/1.0/camera/"'
            attributes += (
                f' OpCamera:MotionPhotoPrimaryPresentationTimestampUs="{timestamp}"'
                f' OpCamera:MotionPhotoOwner="oplus" OpCamera:OLivePhotoVersion="2"'
                f' OpCamera:VideoLength="{video_length or length}"'
            )
            if profile == "oplus":
                attributes += ' OpCamera:MotionPhotoFeatureFlag="1"'
        directory = f"""
        <Container:Directory><rdf:Seq>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary"
                            Item:Length="0" Item:Padding="{padding}"/>
          </rdf:li>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto"
                            Item:Length="{length}" Item:Padding="0"/>
          </rdf:li>
        </rdf:Seq></Container:Directory>"""
    xmp = f"""<x:xmpmeta xmlns:x="adobe:ns:meta/">
      <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
        <rdf:Description rdf:about="" {namespaces} {attributes}>
          {directory}
        </rdf:Description>
      </rdf:RDF></x:xmpmeta>"""
    existing = _xmp_segment(jpeg)
    if existing:
        start, end, previous = existing
        rdf = ET.fromstring(previous).find(f".//{RDF}RDF")
        if rdf is not None:
            # Keep provenance/rights descriptions in the single standard XMP
            # packet. The new Motion Photo directory owns all media offsets.
            descriptions = b"".join(ET.tostring(node, encoding="utf-8") for node in rdf)
            xmp = xmp.encode("utf-8").replace(b"</rdf:RDF>", descriptions + b"</rdf:RDF>", 1)
        else:
            xmp = xmp.encode("utf-8")
        jpeg = jpeg[:start] + jpeg[end:]
    else:
        xmp = xmp.encode("utf-8")
    return _app1(jpeg, XMP_HEADER + xmp)


def _samsung_trailer(video):
    records = (
        (2608, b"MotionPhoto_Data", video),
        (2561, b"Image_UTC_Data", str(time_ns() // 1_000_000).encode("ascii")),
        (2721, b"MCC_Data", b"460"),
        (3169, b"Camera_Capture_Mode_Info", b"1"),
    )
    blocks = [pack("<HHI", 0, kind, len(name)) + name + data for kind, name, data in records]
    directory_offset = sum(map(len, blocks))
    entries = bytearray()
    position = 0
    for (kind, _, _), block in zip(records, blocks):
        entries.extend(pack("<HHII", 0, kind, directory_offset - position, len(block)))
        position += len(block)
    directory = b"SEFH" + pack("<II", 107, len(records)) + entries
    trailer = b"".join(blocks) + directory + pack("<I", len(directory)) + b"SEFT"
    return trailer, 8 + len(records[0][1])


def _vivo_pair(jpeg, video):
    identifier = f"{time_ns() // 100_000:014d}{uuid4().hex[:6]}00000000"
    record = identifier.encode("ascii") + bytes.fromhex("ffffffff1b2a39485766758493a2b3")
    album = b"cameralbum!" + pack(">I", len(record) + 4) + record

    def metadata(fields):
        fields.update({"com.android.camera.livephoto": identifier, "version": 2012})
        data = json.dumps(fields, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        return b"vivo" + data + pack(">I", len(data)) + album

    image_trailer = metadata({
        "com.android.camera.takenmodel": "vivo S15",
        "com.android.camera.camerafacing": "0",
        "com.android.camera.joint.fullview.orientation": 0,
        "com.android.camera.joint.motioncapture": 0,
        "com.android.camera.joint.fullview": False,
    })
    video_metadata = metadata({
        "com.android.camera.takenmodel": "vivo S15",
        "com.android.camera.camerafacing": "0",
        "com.android.camera.imageTime": 44,
        "com.android.camera.moduleid": "live_photo",
        "com.android.camera.faceInfo": {},
    })
    uuid_box = pack(">I", len(video_metadata) + 24) + b"uuidvivoMediaExtInfo" + video_metadata
    return jpeg + image_trailer, video + uuid_box


def _oppo_video(video, photo_size, timestamp):
    top = list(_boxes(video))
    if not top or top[-1][0] != b"moov":
        raise ValueError("OPPO 增强格式需要尾置 moov")
    moov = top[-1][1]
    video_size = None
    for kind, track in _boxes(moov):
        if kind != b"trak":
            continue
        for name, header in _boxes(track):
            if name == b"tkhd":
                width, height = (value >> 16 for value in unpack_from(">II", header, len(header) - 8))
                if width and height:
                    video_size = (width, height)
                    break
        if video_size:
            break
    if video_size is None:
        raise ValueError("OPPO 实况无法读取视频尺寸")
    identity = [1, 0, 0, 0, 1, 0, 0, 0, 1]
    extension = {
        "desc": "OppoMotionVideoExt", "version": 1, "coverFramePts": timestamp,
        "videoOrientation": 0, "videoSize": video_size, "originPhotoSize": photo_size,
        "cropRect": (0, 0, *video_size), "photoCropRect": (0, 0, *photo_size),
        "matrixCount": 0, "photoCropFactor": 1.0, "photoEisCropFactor": (1.0, 1.0),
        "photoCropMatrix": identity, "photoEisMatrix": identity, "subVideoScaleFactor": 0.5,
    }
    content = b"LivePhotoExtension" + json.dumps(extension, separators=(",", ":")).encode("ascii")
    return video[:-(len(moov) + 8)] + _box(b"moov", moov + _box(b"lpex", content))


def _verify_motion_photo(path, profile, video):
    data = path.read_bytes()
    if profile == "vivo":
        movie = path.with_suffix(".mp4").read_bytes()
        marker = b"cameralbum!"
        offset = data.rfind(marker)
        movie_offset = movie.rfind(marker)
        if (offset < 0 or movie_offset < 0 or data[offset:] != movie[movie_offset:]
                or not movie.startswith(video)):
            raise ValueError("vivo 双文件配对校验失败")
        return
    if profile == "huawei":
        length = int(data[-20:].strip().removeprefix(b"LIVE_")) - 20
        recovered = data[-60-length:-60]
    else:
        xmp = _xmp_segment(data)
        if xmp is None:
            raise ValueError("实况 JPEG 缺少 XMP")
        rdf = ET.fromstring(xmp[2])
        fields = next((node.attrib for node in rdf.iter(f"{RDF}Description")
                       if f"{CAMERA}MotionPhoto" in node.attrib or f"{CAMERA}MicroVideo" in node.attrib), None)
        if fields is None:
            raise ValueError("实况 XMP 缺少动态标识")
        if profile == "legacy":
            length = int(fields[f"{CAMERA}MicroVideoOffset"])
        else:
            length_field = next((item.attrib[f"{ITEM}Length"] for item in rdf.iter(f"{CONTAINER}Item")
                                 if item.attrib.get(f"{ITEM}Semantic") == "MotionPhoto"), None)
            if length_field is None:
                raise ValueError("实况 XMP 缺少视频索引")
            length = int(length_field)
        recovered = data[-length:]
        if profile == "samsung":
            directory_length = unpack_from("<I", data, len(data) - 8)[0]
            directory_start = len(data) - 8 - directory_length
            if not data.endswith(b"SEFT") or data[directory_start:directory_start + 4] != b"SEFH":
                raise ValueError("三星实况缺少 SEFT 目录")
            _, tag, offset, block_length = unpack_from("<HHII", data, directory_start + 12)
            block_start = directory_start - offset
            if tag != 2608 or block_start + 8 + len(b"MotionPhoto_Data") != len(data) - length:
                raise ValueError("三星实况视频索引不一致")
            recovered = data[len(data) - length:block_start + block_length]
        if profile == "oplus":
            if int(fields[f"{OPLUS}VideoLength"]) != length:
                raise ValueError("OPPO 实况长度字段不一致")
            moov = next(part for kind, part in _boxes(recovered) if kind == b"moov")
            if not any(kind == b"lpex" and payload.startswith(b"LivePhotoExtension")
                       for kind, payload in _boxes(moov)):
                raise ValueError("OPPO 增强实况缺少 lpex")
    if recovered != video or recovered[4:8] != b"ftyp":
        raise ValueError("实况封装回读失败，视频位置或内容不一致")


def write_motion_photo(directory, name, profile, jpeg, video, duration, photo_size):
    if video[4:8] != b"ftyp":
        raise ValueError("动态片段不是 MP4")
    if profile == "vivo":
        image_data, movie_data = _vivo_pair(jpeg, video)
        path = directory / f"{name}_vivo.jpg"
        path.write_bytes(image_data)
        (directory / f"{name}_vivo.mp4").write_bytes(movie_data)
        _verify_motion_photo(path, profile, video)
        return
    timestamp = round(duration * 500_000) if profile in {"universal", "samsung"} else 0
    if profile == "huawei":
        fields = ("v2_f15", "0:500", f"LIVE_{len(video) + 20}")
        result = jpeg + video + b"".join(field.encode("ascii").ljust(20) for field in fields)
    elif profile == "samsung":
        trailer, padding = _samsung_trailer(video)
        result = _with_xmp(jpeg, profile, len(trailer) - padding, timestamp, padding) + trailer
    else:
        if profile == "oppo":
            timestamp = min(1_500_000, max(0, int((duration - 1 / FPS) * 1_000_000)))
        elif profile == "oplus":
            video = _oppo_video(video, photo_size, timestamp)
        result = _with_xmp(jpeg, profile, len(video), timestamp) + video
    path = directory / f"{name}_MP.jpg"
    path.write_bytes(result)
    _verify_motion_photo(path, profile, video)


class BatchStopped(Exception):
    pass


@dataclass(frozen=True)
class BatchOptions:
    mode: str
    duration: float
    motion: str | None
    profiles: tuple[str, ...]
    keep_audio: bool = False
    size: tuple[int, int] | None = None
    fit: str = "crop"
    random_name: bool = False
    preserve_metadata: bool = True
    artist: str = ""
    copyright_text: str = ""
    camera_presets: tuple[dict, ...] = ()


def _ffmpeg(ffmpeg, arguments, stop, check=True):
    if stop.is_set():
        raise BatchStopped
    with subprocess.Popen(
        [str(ffmpeg), "-nostdin", "-hide_banner", *arguments],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        for _ in range(1200):
            try:
                _, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if stop.is_set():
                    process.kill()
                    process.communicate()
                    raise BatchStopped from None
        else:
            process.kill()
            process.communicate()
            raise ValueError("媒体处理超时")
        message = stderr.decode("utf-8", errors="replace")
        if check and process.returncode:
            raise ValueError(message.strip()[-600:] or "FFmpeg 处理失败")
        return message


def _probe_video(ffmpeg, source, stop):
    info = _ffmpeg(ffmpeg, ["-i", str(source)], stop, check=False)
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not match or not re.search(r"Stream #.*Video:", info):
        raise ValueError("无法读取视频时长或视频流")
    hours, minutes, seconds = map(float, match.groups())
    return hours * 3600 + minutes * 60 + seconds, bool(re.search(r"Stream #.*Audio:", info))


def _fit_graph(size, fit):
    if size is None:
        return "[0:v]scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1[out]"
    width, height = size
    fill = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    if fit == "crop":
        return f"[0:v]{fill},setsar=1[out]"
    return (
        f"[0:v]split[bg][fg];[bg]{fill},boxblur=12:2[blur];"
        f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[subject];"
        "[blur][subject]overlay=(W-w)/2:(H-h)/2,setsar=1[out]"
    )


def _save_source_image(source, cover):
    reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull() and source.suffix.lower() in {".heic", ".heif"}:
        return False
    if image.isNull() or not image.save(str(cover), "JPEG", 95):
        raise ValueError(f"无法读取图片：{reader.errorString()}")
    return True


def _prepare_clip(source, folder, options, ffmpeg, stop, duration, has_audio):
    cover = folder / "cover.jpg"
    clip = folder / "clip.mp4"
    common = ["-loglevel", "error", "-filter_threads", "2", "-filter_complex_threads", "2"]
    silence = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    if options.mode == "image":
        still = folder / "source.jpg"
        if not _save_source_image(source, still):
            _ffmpeg(ffmpeg, [*common, "-i", str(source), "-frames:v", "1", str(still)], stop)
        if options.size:
            _ffmpeg(ffmpeg, [*common, "-i", str(still), "-filter_complex",
                             _fit_graph(options.size, options.fit), "-map", "[out]",
                             "-frames:v", "1", str(cover)], stop)
        else:
            still.rename(cover)
        dimensions = QImageReader(str(cover)).size()
        scale = min(1, 1440 / max(dimensions.width(), dimensions.height())) if not options.size else 1
        width = max(2, int(dimensions.width() * scale / 2) * 2)
        height = max(2, int(dimensions.height() * scale / 2) * 2)
        inputs = ["-loop", "1"] if options.motion is None else []
        graph = (camera_filter(options.motion, width, height, duration) if options.motion else
                 f"scale={width}:{height},setsar=1")
        arguments = [*inputs, "-i", str(cover), *silence, "-vf", graph,
                     "-map", "0:v:0", "-map", "1:a:0"]
    else:
        use_audio = options.keep_audio and has_audio
        arguments = ["-i", str(source)]
        if not use_audio:
            arguments.extend(silence)
        arguments.extend(["-filter_complex", _fit_graph(options.size, options.fit),
                          "-map", "[out]", "-map", "0:a:0" if use_audio else "1:a:0"])
    _ffmpeg(ffmpeg, [*common, *arguments, "-t", str(duration), "-r", str(FPS),
                     "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-ar", "44100",
                     "-map_metadata", "-1", "-map_chapters", "-1", "-brand", "mp42",
                     "-movflags", "+faststart", str(clip)], stop)
    if options.mode != "image":
        _ffmpeg(ffmpeg, [*common, "-i", str(clip), "-frames:v", "1",
                         "-q:v", "2", str(cover)], stop)
    alternate = None
    if TAIL_MOOV_FORMATS.intersection(options.profiles):
        tail_clip = folder / "clip-tail-moov.mp4"
        _ffmpeg(ffmpeg, [*common, "-i", str(clip), "-map", "0", "-c", "copy",
                         "-brand", "mp42", str(tail_clip)], stop)
        alternate = tail_clip.read_bytes()
    return cover, clip.read_bytes(), alternate


def generate_batch(sources, destination, options, ffmpeg, stop: Event, progress, *, exiftool=None):
    """Publish each result atomically, retaining prior successes on cancellation."""
    if options.mode not in {"image", "video"}:
        raise ValueError("请选择图片生成或视频生成")
    if not options.profiles or any(profile not in FORMATS for profile in options.profiles):
        raise ValueError("请选择安卓输出格式")
    if not 1 <= options.duration <= 15:
        raise ValueError("时长须为 1 至 15 秒")
    root = Path(destination) / f"安卓实况_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:6]}"
    root.mkdir()
    completed, errors = 0, []
    for number, (source, relative) in enumerate(sources, 1):
        if stop.is_set():
            break
        try:
            length, audio = ((options.duration, False) if options.mode == "image"
                             else _probe_video(ffmpeg, source, stop))
            if length < 1 / FPS:
                raise ValueError("视频不足一帧")
            progress(number, len(sources), source.name)
            duration = min(options.duration, length)
            stem = (f"{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}"
                    if options.random_name else source.stem)
            stem = f"{number:04d}_{stem[:90]}"
            parent = root / relative
            parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".live-", dir=parent) as temp:
                work = Path(temp)
                cover, video, alternate = _prepare_clip(
                    source, work, options, ffmpeg, stop, duration, audio,
                )
                if exiftool is not None:
                    prepare_metadata(exiftool, source, cover, preserve=options.preserve_metadata,
                                     artist=options.artist, copyright_text=options.copyright_text,
                                     presets=options.camera_presets)
                jpeg = cover.read_bytes()
                dimensions = QImageReader(str(cover)).size()
                photo_size = (dimensions.width(), dimensions.height())
                staged = work / stem
                staged.mkdir()
                for profile in options.profiles:
                    format_dir = staged / FORMATS[profile]
                    format_dir.mkdir()
                    profile_video = alternate if profile in TAIL_MOOV_FORMATS else video
                    write_motion_photo(format_dir, stem, profile, jpeg, profile_video, duration, photo_size)
                if stop.is_set():
                    raise BatchStopped
                staged.rename(parent / stem)
                completed += 1
        except BatchStopped:
            break
        except (OSError, ValueError, ET.ParseError, StopIteration) as exc:
            errors.append(f"{source.name}：{exc}")
    return root, completed, errors, stop.is_set()
