"""Product library imports from the merchant shelf response."""
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import requests
from PIL import Image

from .importers import ImageInput
from .library import sha


CDN = 'https://qimg.xiaohongshu.com/material_space/'
FALLBACK_CDN = 'https://mall-i1.xhscdn.com/material_space/'
FALLBACK_TRANSFORM = '?imageView2/2/w/1024/q/90/format/webp'
PRODUCT_ID = re.compile('[a-f0-9]{24}')
MATERIAL_ID = re.compile('[a-zA-Z0-9_-]{1,128}')
MAX_IMAGE_BYTES = 20 * 1024 * 1024


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_product_images (
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        material TEXT NOT NULL, position INTEGER, asset TEXT REFERENCES assets(id),
        PRIMARY KEY(product_id,material))''')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_product_references (
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        position INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('product','wearing')),
        asset TEXT NOT NULL REFERENCES assets(id), PRIMARY KEY(product_id,position))''')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_product_pushes (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL, track_id TEXT NOT NULL)''')


def install_receipts(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_product_receipts (
        id TEXT PRIMARY KEY, track_id TEXT NOT NULL, product_id TEXT)''')
    c.execute('''INSERT OR IGNORE INTO qianfan_product_receipts(id,track_id,product_id)
        SELECT q.id,q.track_id,d.product_id FROM qianfan_product_pushes q
        JOIN drafts d ON d.id=q.draft_id JOIN products p ON p.id=d.product_id''')


def push_receipt(library, request_id):
    receipts = library.query('''SELECT r.track_id,p.id AS product_id FROM qianfan_product_receipts r
        JOIN products p ON p.id=r.product_id WHERE r.id=?''', (request_id,))
    return receipts[0] if receipts else None


def validate(product):
    if not isinstance(product, dict):
        raise ValueError('千帆商品资料格式异常。')
    key = product.get('id')
    name = product.get('name')
    images = product.get('images')
    if (not isinstance(key, str) or not PRODUCT_ID.fullmatch(key)
            or not isinstance(name, str) or not name.strip() or len(name) > 300
            or not isinstance(images, list) or not 1 <= len(images) <= 50):
        raise ValueError('千帆商品资料不完整，请在商品视图重新搜索。')
    for material in images:
        if not isinstance(material, str) or not MATERIAL_ID.fullmatch(material):
            raise ValueError('千帆返回了无法识别的图片素材。')
    return key, name.strip(), list(dict.fromkeys(images))


def download(material, path):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('离线验证禁止真实千帆图片下载。')
    errors = []
    for url in (CDN + material, FALLBACK_CDN + material + FALLBACK_TRANSFORM):
        try:
            with requests.get(url, stream=True, timeout=(5, 12), allow_redirects=False) as response:
                if response.status_code != 200:
                    errors.append(f'HTTP {response.status_code}')
                    continue
                with path.open('wb') as output:
                    total = 0
                    for block in response.iter_content(65536):
                        total += len(block)
                        if total > MAX_IMAGE_BYTES:
                            raise ValueError('超过 20 MB')
                        output.write(block)
                with Image.open(path) as image:
                    if image.format not in ('JPEG', 'PNG', 'WEBP', 'BMP'):
                        raise ValueError('图片格式不支持')
                    image.verify()
                return
        except requests.RequestException:
            errors.append('连接失败')
        except (OSError, ValueError, Image.DecompressionBombError):
            errors.append('图片读取或校验失败')
    raise ValueError('主地址／备用地址：' + '／'.join(errors))


def gallery(library, product):
    return library.query('''SELECT material,position,asset FROM qianfan_product_images
        WHERE product_id=? AND position IS NOT NULL ORDER BY position''', (product,))


def gallery_paths(library, product):
    return library.paths([image['asset'] for image in gallery(library, product) if image['asset']])


def selected(library, product):
    return library.query('''SELECT role,asset FROM qianfan_product_references
        WHERE product_id=? ORDER BY position''', (product,))


def reference_choices(candidates, result):
    product_images = result.get('product_images')
    wearing_image = result.get('wearing_image')
    if not isinstance(product_images, list) or not 1 <= len(product_images) <= 2:
        raise ValueError('AI 没有返回有效的商品参考图。')
    indices = product_images + ([wearing_image] if wearing_image is not None else [])
    if any(type(index) is not int or not 1 <= index <= len(candidates) for index in indices):
        raise ValueError('AI 返回了图库以外的参考图。')
    if len(set(indices)) != len(indices):
        raise ValueError('AI 返回了重复的参考图。')
    return [('wearing' if index == wearing_image else 'product', candidates[index - 1]['sha256'])
            for index in indices]


def push(library, track, request_id, product, *, fetch=download):
    external_id, name, materials = validate(product)
    with library.lock:
        receipt = push_receipt(library, request_id)
        if receipt is not None:
            return receipt
        found = library.query('SELECT id,track_id FROM products WHERE external_id=?', (external_id,))
        if found:
            key, track = found[0]['id'], found[0]['track_id']
        else:
            if not track:
                tracks = library.query('SELECT id FROM tracks ORDER BY rowid LIMIT 1')
                track = tracks[0]['id'] if tracks else library.save_track('默认')
            key = library.save_product(track, external_id, name)

        def position_images(c):
            c.execute('UPDATE qianfan_product_images SET position=NULL WHERE product_id=?', (key,))
            c.executemany('''INSERT INTO qianfan_product_images(product_id,material,position)
                VALUES (?,?,?) ON CONFLICT(product_id,material) DO UPDATE SET position=excluded.position''',
                ((key, material, position) for position, material in enumerate(materials, 1)))

        library.db.submit(position_images).result()

    failures = []
    with TemporaryDirectory(prefix='xhs-qianfan-') as directory:
        for position, material in enumerate(materials, 1):
            try:
                with library.lock:
                    existing = library.query('''SELECT asset FROM qianfan_product_images
                        WHERE product_id=? AND material=?''', (key, material))[0]['asset']
                    if existing:
                        path, = library.paths([existing])
                        if path.is_file() and sha(path) == existing:
                            continue
                path = Path(directory) / material
                fetch(material, path)
                data = ImageInput(str(path))
                with library.lock:
                    # Recover a missing file at the same managed hash before updating the mapping.
                    asset = library.stage_asset(data)
                    asset['source'] = CDN + material

                    def register(c):
                        library.register(c, [asset])
                        c.execute('UPDATE qianfan_product_images SET asset=? WHERE product_id=? AND material=?',
                                  (asset['id'], key, material))

                    library.db.submit(register).result()
            except (OSError, ValueError, requests.RequestException) as exc:
                failures.append(f'第 {position} 张（{exc}）')
    if failures:
        raise ValueError(f'还有 {len(failures)} 张主图未下载成功。'
                         + '、'.join(failures[:3]) + '。再次推送时会复用已保存的图片。')

    with library.lock:
        library.db.submit(lambda c: c.execute('''INSERT INTO qianfan_product_receipts(id,track_id,product_id)
            SELECT ?,track_id,id FROM products WHERE id=?
            ON CONFLICT(id) DO UPDATE SET track_id=excluded.track_id,product_id=excluded.product_id
            WHERE NOT EXISTS (SELECT 1 FROM products p WHERE p.id=qianfan_product_receipts.product_id)''',
            (request_id, key))).result()
        receipt = push_receipt(library, request_id)
        if receipt is None:
            raise ValueError('商品已删除，请重新推送。')
        return receipt
