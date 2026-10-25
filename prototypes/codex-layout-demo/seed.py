"""Copy only previously isolated demo assets. Never opens a production database."""
import hashlib
import json
from pathlib import Path
import shutil


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def seed(destination):
    destination = Path(destination).resolve()
    catalog = destination / 'catalog.json'
    if catalog.is_file():
        return json.loads(catalog.read_text(encoding='utf-8'))
    repository = Path(__file__).resolve().parents[2]
    proof = repository / 'artifacts/codex-control-demo-20261024-01'
    sample = json.loads((proof / 'sample.json').read_text(encoding='utf-8'))
    result = json.loads((proof / 'rounds/02-rewrite/result.json').read_text(encoding='utf-8'))
    verification = json.loads((proof / 'verification.json').read_text(encoding='utf-8'))
    assets = destination / 'assets'
    assets.mkdir(parents=True, exist_ok=True)
    paths = {}
    hashes = {}
    for item in sample['images']:
        source = proof / item['path']
        if sha(source) != item['sha256']:
            raise ValueError('已有隔离样本的哈希发生变化。')
        target = assets / (item['role'] + source.suffix)
        shutil.copyfile(source, target)
        paths[item['role']] = target.relative_to(destination).as_posix()
        hashes[paths[item['role']]] = sha(target)
    source = Path(verification['image']['path'])
    if sha(source) != verification['image']['sha256']:
        raise ValueError('已有验证图片的哈希发生变化。')
    target = assets / 'candidate.png'
    shutil.copyfile(source, target)
    paths['candidate'] = target.relative_to(destination).as_posix()
    hashes[paths['candidate']] = sha(target)
    value = dict(product=sample['product'], original=sample['original'],
                 candidate={k: result[k] for k in ('title', 'body', 'topics')}, images=paths,
                 asset_hashes=hashes, simulated=True,
                 note='第1张为已验证目标原图与结果，第2、3张是商品参考样图占位；不代表完整笔记图库。')
    catalog.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    return value
