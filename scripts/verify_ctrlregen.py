"""Run one real CtrlRegen image, without scores, in an isolated restored library."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xhs_assistant.library import Library, sha
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.production import Production
from xhs_assistant.image_processing import ImageProcessing

parser = argparse.ArgumentParser()
parser.add_argument('--backup', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--count', type=int, default=1)
args = parser.parse_args()
if args.output.exists(): parser.error('输出目录须不存在')
Library.restore(args.backup, args.output/'data')
runtime = Runtime(args.output/'data')
try:
    lib = Library(runtime); p = Production(lib); service = ImageProcessing(lib)
    d = lib.query('SELECT * FROM drafts ORDER BY rowid LIMIT 1')[0]
    detail = p.detail(d['track_id'],d['id']); slots = [s for s in detail['slots'] if s['active']][:args.count]
    if not slots: raise ValueError('没有可处理图片')
    slot=slots[0]; originals={s['path']:sha(s['path']) for s in slots}; settings = service.settings()
    jobs = service.submit(d['track_id'],d['id'],d['revision'],[s['id'] for s in slots],settings)
    service.run(jobs,settings)
    results = service.jobs(d['track_id'],d['id']); job = next(j for j in results if j['id']==jobs[0]['id'])
    report = {'passed':all(j['state']=='succeeded' for j in results), 'job':job, 'jobs':results,
              'original_unchanged':all(sha(path)==value for path,value in originals.items()),
              'input_path':str(slot['path']), 'score_synthid':False,
              'boundary':'单张真实 CtrlRegen 运行；未证明去暗水印效果或所有商品细节保真'}
    if job['output_version']:
        output = lib.query('SELECT asset_id FROM image_versions WHERE id=?',(job['output_version'],))[0]['asset_id']
        report['output_path']=str(lib.paths([output])[0])
    write_json(args.output/'report.json',report)
    print(json.dumps(report,ensure_ascii=False))
finally: runtime.close()
