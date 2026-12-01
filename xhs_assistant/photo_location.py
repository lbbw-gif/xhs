"""Per-note map anchors, Amap lookup and EXIF coordinates."""
from dataclasses import asdict, dataclass
import json
from math import asin, atan2, cos, isfinite, pi, sin, sqrt
import os
from pathlib import Path
from random import Random
import re

import requests

from .storage import write_json


# Reuse the old last-location preference as the library-wide default.
_DEFAULT_LOCATION_KEY = 'photo_location_last'
# Earlier versions replaced the metadata row on every confirmed selection.
_LEGACY_LOCATION = "SELECT value FROM app_meta WHERE key GLOB 'photo_location:*' ORDER BY rowid DESC LIMIT 1"


@dataclass(frozen=True)
class PhotoLocation:
    lng: float
    lat: float
    address: str


def coordinates(lng, lat):
    if (type(lng) not in (int, float) or type(lat) not in (int, float)
            or not isfinite(lng) or not isfinite(lat) or not -180 <= lng <= 180 or not -90 <= lat <= 90):
        raise ValueError('地图经纬度无效。')
    return round(lng, 6), round(lat, 6)


def note_anchor(library, key, connection=None):
    setting = 'photo_location:' + key
    if connection is None:
        raw = library.db.get(setting, 'null')
    else:
        row = connection.execute('SELECT value FROM app_meta WHERE key=?', (setting,)).fetchone()
        raw = row[0] if row else 'null'
    return json.loads(raw)


def default_anchor(library, connection=None):
    if connection is None:
        return library.db.submit(lambda c: default_anchor(library, c)).result()
    row = connection.execute(f'SELECT COALESCE((SELECT value FROM app_meta WHERE key=?), ({_LEGACY_LOCATION}))',
                             (_DEFAULT_LOCATION_KEY,)).fetchone()
    return json.loads(row[0]) if row[0] is not None else None


def save_default_anchor(library, location):
    with library.lock:
        library.db.set(_DEFAULT_LOCATION_KEY, json.dumps(asdict(location) if location else None, ensure_ascii=False))


def pin_live_anchor(library, track, key):
    """Resolve the note's address at generation time and keep it for retries."""
    def save(c):
        if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (key, track)).fetchone():
            raise ValueError('当前笔记已变化，请重新选点。')
        anchor = note_anchor(library, key, c)
        if anchor is not None:
            return anchor
        anchor = default_anchor(library, c)
        if anchor is not None:
            c.execute('INSERT OR REPLACE INTO app_meta (key,value) VALUES (?,?)',
                      ('photo_location:' + key, json.dumps(anchor, ensure_ascii=False)))
        return anchor

    with library.lock:
        return library.db.submit(save).result()


def save_anchor(library, track, key, location):
    setting = 'photo_location:' + key

    def save(c):
        if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (key, track)).fetchone():
            raise ValueError('当前笔记已变化，请重新选点。')
        # Freeze the legacy fallback before changing the per-note rows it reads.
        c.execute(f"INSERT OR IGNORE INTO app_meta (key,value) VALUES (?, COALESCE(({_LEGACY_LOCATION}), 'null'))",
                  (_DEFAULT_LOCATION_KEY,))
        if location is None:
            c.execute('DELETE FROM app_meta WHERE key=?', (setting,))
        else:
            value = json.dumps(asdict(location), ensure_ascii=False)
            c.execute('INSERT OR REPLACE INTO app_meta VALUES (?,?)', (setting, value))

    with library.lock:
        library.db.submit(save).result()


def config_path():
    return Path(os.environ['LOCALAPPDATA']) / 'XhsAssistant' / 'amap.json'


def read_config():
    try:
        return validate_keys(json.loads(config_path().read_text(encoding='utf-8')))
    except (OSError, ValueError):
        raise ValueError('请先配置高德地图的两类 Key 和 JS 安全密钥。') from None


def validate_keys(values):
    keys = ('js_key', 'js_secret', 'web_key')
    if not isinstance(values, dict) or any(not re.fullmatch('[a-fA-F0-9]{32}', str(values.get(key, ''))) for key in keys):
        raise ValueError('请填写完整的高德 Key 和安全密钥。')
    return {key: values[key] for key in keys}


def save_config(values):
    write_json(config_path(), validate_keys(values))


def _geocode(kind, params, key):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('当前为离线模式，无法查询高德地图。')
    try:
        response = requests.get('https://restapi.amap.com/v3/geocode/' + kind,
                                params={**params, 'key': key}, timeout=(4, 8), allow_redirects=False)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        raise ValueError('高德地图查询失败，请检查网络后重试。') from None
    if not isinstance(payload, dict):
        raise ValueError('高德地图返回了无法读取的结果。')
    if payload.get('status') != '1':
        code = str(payload.get('infocode', ''))
        code = f'（{code}）' if re.fullmatch('[0-9]{5}', code) else ''
        raise ValueError(f'高德地图拒绝查询{code}，请检查 Web 服务 Key 和配额。')
    return payload


def resolve_address(lng, lat, key):
    lng, lat = coordinates(lng, lat)
    payload = _geocode('regeo', {'location': f'{lng:.6f},{lat:.6f}', 'extensions': 'base'}, key)
    match = payload.get('regeocode')
    address = match.get('formatted_address') if isinstance(match, dict) else None
    if not isinstance(address, str) or not address.strip():
        raise ValueError('此坐标未查到地址，请换一个位置。')
    return PhotoLocation(lng, lat, address.strip())


def find_address(address, key):
    payload = _geocode('geo', {'address': address}, key)
    options = []
    matches = payload.get('geocodes')
    for row in matches[:6] if isinstance(matches, list) else ():
        try:
            lng, lat = coordinates(*(float(value) for value in row['location'].split(',')))
            label = row['formatted_address']
            if isinstance(label, str) and label.strip():
                options.append(asdict(PhotoLocation(lng, lat, label.strip())))
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
    return options


def nearby_point(lng, lat, random):
    bearing = random.random() * 2 * pi
    # Leave a margin for the six-decimal rounding used by Amap's Web API.
    distance = 199.8 * sqrt(random.random()) / 6371008.8
    latitude, longitude = lat * pi / 180, lng * pi / 180
    shifted = asin(sin(latitude) * cos(distance) + cos(latitude) * sin(distance) * cos(bearing))
    meridian = longitude + atan2(sin(bearing) * sin(distance) * cos(latitude),
                                 cos(distance) - sin(latitude) * sin(shifted))
    return coordinates((meridian * 180 / pi + 180) % 360 - 180, shifted * 180 / pi)


def to_wgs84(lng, lat):
    if not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271):
        return lng, lat
    longitude, latitude = lng, lat
    for _ in range(4):
        x, y = longitude - 105, latitude - 35
        ripple = (20 * sin(6 * x * pi) + 20 * sin(2 * x * pi)) * 2 / 3
        north = (-100 + 2*x + 3*y + .2*y*y + .1*x*y + .2*sqrt(abs(x)) + ripple
                 + (20*sin(y*pi) + 40*sin(y*pi/3) + 160*sin(y*pi/12) + 320*sin(y*pi/30)) * 2 / 3)
        east = (300 + x + 2*y + .1*x*x + .1*x*y + .1*sqrt(abs(x)) + ripple
                + (20*sin(x*pi) + 40*sin(x*pi/3) + 150*sin(x*pi/12) + 300*sin(x*pi/30)) * 2 / 3)
        angle = latitude * pi / 180
        eccentricity = .006693421622965943
        factor = 1 - eccentricity * sin(angle)**2
        latitude = lat - north * 180 / (6378245 * (1 - eccentricity) / factor**1.5 * pi)
        longitude = lng - east * 180 / (6378245 / sqrt(factor) * cos(angle) * pi)
    return longitude, latitude


def locate_image(anchor, key, row, web_key):
    random = Random(f'{key}:{row["id"]}:{row["adopted_version_id"]}:{anchor["lng"]}:{anchor["lat"]}')
    point = nearby_point(anchor['lng'], anchor['lat'], random)
    located = resolve_address(*point, web_key)
    lng, lat = to_wgs84(located.lng, located.lat)
    return PhotoLocation(lng, lat, located.address)
