"""Optional private-sample acceptance. Copies to new isolated data only."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.library import Library
from xhs_assistant.importers import sha

p=argparse.ArgumentParser();p.add_argument('--samples',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
if args.output.exists():p.error('输出目录必须不存在')
files=[f for f in args.samples.rglob('*') if f.is_file()];before={str(f):sha(f) for f in files}
r=Runtime(args.output/'data');lib=Library(r)
try:
 track=lib.save_track('耳饰');other=lib.save_track('项链')
 workbook=next((args.samples/'飞书').glob('*.xlsx'));zip_path=next((args.samples/'飞书').glob('*.zip'))
 directory=next(d for d in (args.samples/'飞书').iterdir() if d.is_dir())
 plain=lib.preview(track,'note',workbook,directory);packed=lib.preview(track,'note',workbook,zip_path)
 assert len(plain)==len(packed)==12
 assert [i.fingerprint for i in plain]==[i.fingerprint for i in packed]
 assert sum(len(i.images) for i in plain)==54
 assert all(all(w=='缺正文' for w in i.warnings) for i in plain),[i.warnings for i in plain]
 imported=lib.import_items(track,packed);assert imported['added']==12 and not imported['failed']
 duplicate=lib.import_items(track,lib.preview(track,'note',workbook,directory));assert duplicate['added']==0 and duplicate['skipped']==12
 assert lib.list_notes(other)==[]
 products=lib.preview(track,'product',args.samples/'GPT')
 # Preview only: GPT product-folder candidates are not asserted to be true product reference photographs.
 assert len(products)==6
 backup=args.output/'完整备份.zip';lib.backup(backup);restore=args.output/'restored';lib.restore(backup,restore)
 rr=Runtime(restore)
 try:
  restored=Library(rr);assert len(restored.list_notes(track))==12
  assert sum(len(json.loads(n['images'])) for n in restored.list_notes(track))==54
  assert restored.audit_assets()=={'damaged':[],'unregistered':[]}
 finally:rr.close()
 assert {str(f):sha(f) for f in files}==before
 report={'passed':True,'notes':12,'images':54,'zip_and_directory_identical':True,'duplicate_skipped':12,'missing_body_notes':sum('缺正文' in i.warnings for i in plain),
         'product_folder_candidates':len(products),'ambiguous_product_folders':sum(not i.selected for i in products),
         'backup_restore':True,'source_unchanged':True,'boundary':'独立样本；GPT目录只验证候选预览，不自动作为真实商品资料'}
 write_json(args.output/'report.json',report);print(json.dumps(report,ensure_ascii=False))
finally:r.close()
