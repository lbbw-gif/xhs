"""Explicit, read-only extraction of the one user-authorized sample. No AI calls."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3

from PIL import Image

SAMPLE = '209c551d837542bbbfd9bcc286206c07'


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(destination, repository):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('隔离目录已存在，不能覆盖或重置请求次数。')
    meta = json.loads((repository / 'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    settings_path = Path(meta['executable']).parent / 'settings.json'
    settings = json.loads(settings_path.read_text(encoding='utf-8-sig'))
    source_root = Path(settings['data_dir']).resolve()
    conn = sqlite3.connect((source_root / 'xhs.sqlite3').as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        draft = dict(conn.execute('SELECT * FROM drafts WHERE id=?', (SAMPLE,)).fetchone())
        product = dict(conn.execute('SELECT * FROM products WHERE id=?', (draft['product_id'],)).fetchone())
        copy = dict(conn.execute('SELECT * FROM copy_drafts WHERE draft_id=?', (SAMPLE,)).fetchone())
        slot = dict(conn.execute('SELECT * FROM image_slots WHERE draft_id=? AND active=1 ORDER BY position,rowid LIMIT 1', (SAMPLE,)).fetchone())
        references = json.loads(product['images'])
        if len(references) != 2 or not all(copy[f].strip() for f in ('title', 'body', 'topics')):
            raise ValueError('已选样本发生变化，请重新核对，不自动换样本。')
        requested = [('product-1', references[0]), ('product-2', references[1]), ('target-1', slot['source_asset_id'])]
        files = []
        for role, aid in requested:
            asset = dict(conn.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone())
            source = (source_root / asset['path']).resolve()
            if not source.is_relative_to(source_root) or digest(source) != asset['sha256']:
                raise ValueError('样本素材路径或哈希异常。')
            with Image.open(source) as image:
                size = image.size
                image.verify()
            files.append(dict(role=role, asset_id=aid, source=str(source), sha256=asset['sha256'], size=size))
    finally:
        conn.close()
    destination.mkdir(parents=True)
    (destination / 'input').mkdir()
    for item in files:
        relative = 'input/' + item['role'] + Path(item['source']).suffix.lower()
        target = destination / relative
        shutil.copyfile(item['source'], target)
        if digest(target) != item['sha256']:
            raise ValueError('复制校验失败。')
        item['path'] = relative
    package = dict(batch_id=destination.name, source_draft_id=SAMPLE,
                   product={k: product[k] for k in ('id', 'name', 'features', 'specs')},
                   original={k: copy[k] for k in ('title', 'body', 'topics')},
                   source_slot_id=slot['id'], images=files,
                   scope=dict(max_rounds=3, max_image_rounds=1, no_retry=True))
    (destination / 'sample.json').write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding='utf-8')
    executable = shutil.which('codex')
    if not executable:
        raise ValueError('找不到本机 Codex。样本已复制，但未发送请求。')
    settings = dict(codex=executable, model='gpt-6.1-sol', effort='low', copy_timeout=180, image_timeout=600)
    (destination / 'settings.json').write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding='utf-8')
    return dict(package=str(destination), source_draft_id=SAMPLE, copied_images=len(files), ai_requests=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.destination, Path(__file__).resolve().parents[2]), ensure_ascii=False))
