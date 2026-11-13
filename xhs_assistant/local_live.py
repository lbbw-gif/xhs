"""Render a local camera move and package an Apple Live Photo pair."""

import os
from pathlib import Path
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile

from PySide6.QtGui import QImageReader


FPS = 30
DURATION = 3
_PHASE = "PI*on/{last_frame}"
_EASE = f"(1-cos({_PHASE}))/2"
MOTIONS = {
    "镜头微晃": ("1.024", f"0.5+0.24*sin(2*{_PHASE})", f"0.5+0.16*sin(4*{_PHASE})"),
    "缓慢放大": (f"1.006+0.024*({_EASE})", "0.5", "0.5"),
    "缓慢缩小": (f"1.03-0.024*({_EASE})", "0.5", "0.5"),
    "左右平移": ("1.03", f"0.15+0.7*({_EASE})", "0.5"),
    "上下平移": ("1.03", "0.5", f"0.15+0.7*({_EASE})"),
    "斜向平移": ("1.03", f"0.2+0.6*({_EASE})", f"0.2+0.6*({_EASE})"),
    "推近并平移": (f"1.006+0.024*({_EASE})", f"0.3+0.35*({_EASE})", "0.35"),
    "呼吸缩放": (f"1.006+0.012*(1-cos(2*{_PHASE}))", "0.5", "0.5"),
}


def _u32(*values):
    return pack(f">{len(values)}I", *values)


def camera_filter(motion, width, height, duration=DURATION):
    frames = round(FPS * duration)
    zoom, x, y = (value.format(last_frame=frames - 1) for value in MOTIONS[motion])
    return (
        f"scale={width * 3}:{height * 3}:flags=lanczos,"
        f"zoompan=z='{zoom}':x='(iw-iw/zoom)*({x})':y='(ih-ih/zoom)*({y})':"
        f"d={frames}:s={width}x{height}:fps={FPS},setsar=1,format=yuv420p"
    )


def _box(kind, payload):
    return _u32(len(payload) + 8) + kind + payload


def _boxes(data):
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError("MOV 媒体块头不完整")
        size, kind = unpack_from(">I4s", data, offset)
        if size < 8 or offset + size > len(data):
            raise ValueError("MOV 媒体块大小无效")
        yield kind, data[offset + 8:offset + size]
        offset += size


def _pair_jpeg(jpeg, identifier):
    value = identifier.encode("ascii") + b"\0"
    note = b"Apple iOS\0\0\x01MM" + pack(">HHHIII", 1, 17, 2, len(value), 32, 0) + value
    tiff = b"MM" + pack(">HIH", 42, 8, 2)
    tiff += pack(">HHIHH", 274, 3, 1, 1, 0)
    tiff += pack(">HHII", 34665, 4, 1, 38) + _u32(0)
    tiff += pack(">HHHII", 1, 37500, 7, len(note), 56) + _u32(0)
    exif = b"Exif\0\0" + tiff + note
    return jpeg[:2] + b"\xff\xe1" + pack(">H", len(exif) + 2) + exif + jpeg[2:]


def _still_track(track_id, timescale, sample_offset):
    duration = max(1, round(timescale / 600))
    matrix = _u32(65536, 0, 0, 0, 65536, 0, 0, 0, 1 << 30)
    tkhd = _box(b"tkhd", _u32(15, 0, 0, track_id, 0, duration, 0, 0)
                + bytes(8) + matrix + bytes(8))
    edts = _box(b"edts", _box(b"elst", _u32(0, 1, duration, 0, 65536)))
    key = _box(b"keyd", b"mdta" + b"com.apple.quicktime.still-image-time")
    keys = _box(b"keys", _box(_u32(1), key + _box(b"dtyp", _u32(0, 65))))
    entry = _box(b"mebx", _u32(0, 1) + keys)
    stbl = _box(b"stbl", b"".join((
        _box(b"stsd", _u32(0, 1) + entry),
        _box(b"stts", _u32(0, 1, 1, 1)),
        _box(b"stsc", _u32(0, 1, 1, 1, 1)),
        _box(b"stsz", _u32(0, 9, 1)),
        _box(b"stco", _u32(0, 1, sample_offset)),
    )))
    gmhd = _box(b"gmhd", _box(b"gmin", bytes.fromhex("00000000408000800080000000000000")))
    handler = _box(b"hdlr", _u32(0) + b"dhlralisappl" + bytes(8) + b"\x17Core Media Data Handler")
    dinf = _box(b"dinf", _box(b"dref", _u32(0, 1) + _box(b"alis", _u32(1))))
    minf = _box(b"minf", gmhd + handler + dinf + stbl)
    mdhd = _box(b"mdhd", _u32(0, 0, 0, 600, 1) + bytes.fromhex("55c40000"))
    handler = _box(b"hdlr", _u32(0) + b"mhlrmetaappl" + _u32(1, 0) + b"\x13Core Media Metadata")
    return _box(b"trak", tkhd + edts + _box(b"mdia", mdhd + handler + minf))


def _pair_movie(movie):
    top = list(_boxes(movie))
    if not top or top[-1][0] != b"moov" or not any(kind == b"mdat" for kind, _ in top):
        raise ValueError("无法配对当前 MOV 结构")
    children = list(_boxes(top[-1][1]))
    header = next(payload for kind, payload in children if kind == b"mvhd")
    timescale = unpack_from(">I", header, 12)[0]
    track_ids = [
        unpack_from(">I", value, 12)[0]
        for kind, payload in children if kind == b"trak"
        for name, value in _boxes(payload) if name == b"tkhd"
    ]
    track_id = max(track_ids) + 1
    prefix = movie[:-(len(top[-1][1]) + 8)]
    moov = b"".join(_box(kind, header[:-4] + _u32(track_id + 1) if kind == b"mvhd" else data)
                    for kind, data in children)
    sample = _box(b"mdat", _u32(9, 1) + b"\xff")
    return prefix + sample + _box(b"moov", moov + _still_track(track_id, timescale, len(prefix) + 8))


def export_local_live(source, destination, motion, ffmpeg):
    """Publish a complete pair to a new directory under destination."""
    identifier = str(uuid4()).upper()
    basename = f"IMG_{identifier}"
    destination = Path(destination)
    reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        raise ValueError(f"无法读取当前成品图：{reader.errorString()}")
    scale = min(1, 1440 / max(image.width(), image.height()))
    width = max(2, int(image.width() * scale / 2) * 2)
    height = max(2, int(image.height() * scale / 2) * 2)
    with TemporaryDirectory(prefix=".live-", dir=destination) as work:
        work = Path(work)
        source_jpeg = work / "source.jpg"
        if not image.save(str(source_jpeg), "JPEG", 98):
            raise ValueError("无法编码实况封面")
        raw_movie = work / "video.mov"
        try:
            subprocess.run([
                str(ffmpeg), "-nostdin", "-v", "error", "-filter_threads", "2",
                "-i", str(source_jpeg), "-vf", camera_filter(motion, width, height), "-an",
                "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
                "-movflags", "use_metadata_tags",
                "-metadata", f"com.apple.quicktime.content.identifier={identifier}",
                str(raw_movie),
            ], check=True, capture_output=True, timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode("utf-8", errors="replace").strip()[-700:]
            raise ValueError(f"FFmpeg 生成失败：{detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("FFmpeg 生成超时") from exc
        staged = work / basename
        staged.mkdir()
        photo = staged / f"{basename}.jpg"
        movie = staged / f"{basename}.mov"
        photo.write_bytes(_pair_jpeg(source_jpeg.read_bytes(), identifier))
        movie.write_bytes(_pair_movie(raw_movie.read_bytes()))
        with ZipFile(staged / f"{basename}.livp", "w", compression=ZIP_STORED) as archive:
            archive.write(photo, photo.name)
            archive.write(movie, movie.name)
        output = destination / basename
        os.rename(staged, output)
        return output
