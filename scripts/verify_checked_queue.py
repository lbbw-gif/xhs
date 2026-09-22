"""Real two-draft queue verification on isolated copied sample images."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.library import Library,sha
from xhs_assistant.production import Production
from xhs_assistant.image_processing import ImageProcessing
from xhs_assistant.importers import Candidate,ImageInput

out=Path(sys.argv[1]).resolve()
out.mkdir(parents=True,exist_ok=False)
source=Path(json.loads(Path('artifacts/2c-ctrlregen-001/report.json').read_text(encoding='utf-8'))['input_path'])
runtime=Runtime(out/'data')
try:
 lib=Library(runtime);p=Production(lib);s=ImageProcessing(lib)
 t=lib.save_track('隔离验证');product=lib.save_product(t,'queue-test')
 lib.import_items(t,[Candidate('note','queue','跨篇验证','隔离样本',images=[ImageInput(str(source))],source_key='queue',fingerprint='queue')])
 drafts=p.create_plan(p.preview(t,product,'boost',None,2))
 settings=s.settings();snapshot=s.submit_checked(t,product,drafts,settings)
 jobs=snapshot['jobs'];before={j['path']:sha(j['path']) for j in jobs}
 s.run(jobs,settings)
 states=s.queue_status([j['id'] for j in jobs])
 events=[]
 for path in (out/'data/jobs').glob('ctrlregen-*/events.jsonl'):
  for line in path.read_text(encoding='utf-8').splitlines():
   try:event=json.loads(line)
   except ValueError:continue
   if event.get('event')=='complete':events.append(event)
 passed=len(states)==2 and all(j['state']=='succeeded' for j in states)
 report={'passed':passed,'draft_count':len(drafts),'states':states,'originals_unchanged':all(sha(path)==v for path,v in before.items()),'complete_events':events,'boundary':'隔离样本跨两篇处理；不代表画质评分或跨独立批次保温'}
 if passed:report['reuse_check']=s.submit_checked(t,product,drafts,settings)
 write_json(out/'report.json',report)
 print(json.dumps({'passed':passed,'report':str(out/'report.json'),'events':len(events)},ensure_ascii=False))
 if not passed:raise SystemExit(1)
finally:runtime.close()
