"""Read, preserve and verify selected photo metadata before Motion Photo muxing."""

from datetime import datetime, timezone
from hashlib import file_digest
import json
from math import isclose
import os
from pathlib import Path
import subprocess


PHOTO_TAGS = (
    "DateTimeOriginal", "OffsetTimeOriginal", "SubSecTimeOriginal",
    "ExposureTime", "FNumber", "ISO", "FocalLength", "FocalLengthIn35mmFormat",
    "Artist", "Copyright",
)
XMP_TAGS = ("DigitalSourceType", "Creator", "Rights", "Title")
GPS_TAGS = ("GPSLatitude", "GPSLatitudeRef", "GPSLongitude", "GPSLongitudeRef", "GPSMapDatum",
            "GPSAreaInformation", "GPSDateStamp", "GPSTimeStamp")
PRESET_TAGS = (
    "Make", "Model", "FNumber", "ApertureValue", "FocalLength",
    "FocalLengthIn35mmFormat", "ISO", "ExposureTime", "ShutterSpeedValue",
    "ExposureCompensation",
)


def load_camera_presets(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    presets = tuple(row["exif"] for row in document["presets"])
    if document.get("version") != 1 or not presets or any(
        set(preset) != set(PRESET_TAGS) for preset in presets
    ):
        raise ValueError("拍摄预设文件格式不正确")
    return presets


def _matches(name, actual, expected):
    if actual is None:
        return False
    if name in PRESET_TAGS[2:]:
        # EXIF rationals and APEX values can round during encoding.
        return isclose(float(actual), float(expected), rel_tol=1e-4, abs_tol=1e-9)
    return actual == expected


def _invoke(exiftool, directory, *args):
    # A UTF-8 argfile lets ExifTool resolve Unicode paths without a Windows
    # ANSI argv round-trip. The subprocess only receives ASCII file arguments.
    arguments = directory / "metadata-args.txt"
    if any("\n" in value or "\r" in value for value in args):
        raise ValueError("元数据或文件路径不能包含换行")
    arguments.write_text("\n".join(args) + "\n", encoding="utf-8")
    try:
        result = subprocess.run(
            [str(exiftool), "-charset", "filename=UTF8", "-@", arguments.name],
            cwd=directory, capture_output=True, timeout=25,
            env={**os.environ, "LC_ALL": "C", "LC_CTYPE": "C", "LANG": "C"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("ExifTool 处理超时") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-450:]
        raise ValueError(f"ExifTool 处理失败：{detail}")
    return result.stdout


def _read(exiftool, directory, filename, tags):
    raw = _invoke(exiftool, directory, "-j", "-n", *tags, filename)
    values, = json.loads(raw)
    return {key: value for key, value in values.items() if key != "SourceFile"}


def prepare_metadata(exiftool, source, cover, *, preserve, artist="", copyright_text="", presets=(),
                     stamp_modified=True, location=None, location_time=None):
    """Update only the still cover and verify the selected tags by reading it back."""
    directory = cover.parent
    requested = [*(f"-EXIF:{tag}" for tag in PHOTO_TAGS), *(f"-XMP:{tag}" for tag in XMP_TAGS)]
    before = _read(exiftool, directory, str(Path(source).resolve()), requested) if preserve else {}
    tags = [flag for flag in requested if flag.split(":", 1)[1] in before]
    changes = ["-overwrite_original"]
    if tags:
        changes.extend(["-tagsFromFile", str(Path(source).resolve()), *tags])
    expected = dict(before)
    if location is not None:
        gps_time = (location_time or datetime.now(timezone.utc)).astimezone(timezone.utc)
        gps = dict(GPSLatitude=abs(location.lat), GPSLatitudeRef="N" if location.lat >= 0 else "S",
                   GPSLongitude=abs(location.lng), GPSLongitudeRef="E" if location.lng >= 0 else "W",
                   GPSMapDatum="WGS-84", GPSAreaInformation=location.address,
                   GPSDateStamp=gps_time.strftime("%Y:%m:%d"), GPSTimeStamp=gps_time.strftime("%H:%M:%S"))
        changes.extend(["-charset", "exif=UTF8", *(f"-GPS:{tag}={value}" for tag, value in gps.items())])
        requested.extend(f"-GPS:{tag}" for tag in GPS_TAGS)
        expected.update(gps)
    if artist:
        changes.append(f"-EXIF:Artist={artist}")
        expected["Artist"] = artist
    if copyright_text:
        changes.append(f"-EXIF:Copyright={copyright_text}")
        expected["Copyright"] = copyright_text
    if presets:
        with Path(source).open("rb") as file:
            digest = file_digest(file, "sha256").hexdigest()
        preset = presets[int(digest[:8], 16) % len(presets)]
        selected = {**preset, "ImageUniqueID": digest[:32]}
        changes.extend(f"-EXIF:{name}={value}" for name, value in selected.items())
        requested.extend(f"-EXIF:{name}" for name in selected if name not in PHOTO_TAGS)
        expected.update(selected)
        if stamp_modified:
            now = datetime.now().astimezone()
            offset = now.strftime("%z")
            modified = now.strftime("%Y:%m:%d %H:%M:%S") + offset[:3] + ":" + offset[3:]
            changes.append(f"-XMP-xmp:ModifyDate={modified}")
            requested.append("-XMP-xmp:ModifyDate")
            expected["ModifyDate"] = modified
    if len(changes) > 1:
        _invoke(exiftool, directory, *changes, cover.name)
    after = _read(exiftool, directory, cover.name, requested)
    for name, value in expected.items():
        actual = after.get(name)
        if name in ("GPSLatitude", "GPSLongitude"):
            matches = isinstance(actual, (int, float)) and isclose(actual, value, rel_tol=0, abs_tol=1e-6)
        else:
            matches = _matches(name, actual, value)
        if not matches:
            raise ValueError(f"照片元数据回读不一致：{name}")
    return len(expected)
