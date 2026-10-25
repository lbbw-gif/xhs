"""Create a real-library trial from the already authorized cached demo inputs only."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.library import Library,sha
from xhs_assistant.importers import Candidate,ImageInput
from xhs_assistant.production import Production

ROOT=Path(__file__).resolve().parents[1]


def main():
    cached=ROOT/'artifacts/codex-control-demo-20261024-01'
    sample=json.loads((cached/'sample.json').read_text(encoding='utf-8'))
    directory=ROOT/'BETA试用资料/图文联合制作-20261025-01'
    if directory.exists():raise ValueError('试用目录已存在，拒绝覆盖。')
    inputs=[]
    for item in sample['images']:
        path=(cached/item['path']).resolve()
        assert path.is_relative_to(cached.resolve()) and sha(path)==item['sha256']
        inputs.append((item,path))
    assert len(inputs)==3 and [i['role'] for i,_ in inputs]==['product-1','product-2','target-1']
    runtime=Runtime(directory)
    try:
        lib=Library(runtime);track=lib.save_track('耳饰 · BETA隔离试用')
        p=sample['product'];original=sample['original']
        product=lib.save_product(track,'BETA-SAMPLE-001',name=p['name'],features=p['features'],specs=p['specs'],
            images=[ImageInput(str(path)) for item,path in inputs if item['role'].startswith('product-')])
        lib.import_items(track,[Candidate('note','BETA隔离样本',original['title'],original['body'],original['topics'],
            images=[ImageInput(str(inputs[-1][1]))],source_key='cached-beta-sample-1',fingerprint=inputs[-1][0]['sha256'])])
        production=Production(lib);key=production.create_plan(production.preview(track,product,'boost',None,1))[0]
        assert len(production.detail(track,key)['slots'])==1
        assert lib.query('SELECT * FROM codex_rounds')==[] and lib.query('SELECT * FROM content_audits')==[]
        assert lib.audit_assets()['damaged']==[]
        for item,path in inputs:assert sha(path)==item['sha256']
        report=dict(data_dir=str(directory),track_id=track,product_id=product,draft_id=key,
            source='already-authorized cached sample; no formal database opened',source_draft_id=sample['source_draft_id'],
            product_images=2,target_images=1,credential_files_copied=0,ai_requests=0,inputs_sha256=[i['sha256'] for i,_ in inputs])
        write_json(ROOT/'artifacts/codex-beta-trial.json',report)
        print(json.dumps(report,ensure_ascii=True))
    finally:runtime.close()


if __name__=='__main__':main()
