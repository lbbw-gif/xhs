"""Real two-draft queue verification on isolated copied sample images."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.library import Library,sha
from xhs_assistant.production import Production
from xhs_assistant.image_processing import ImageProcessing
from xhs_assistant.integrations.engine_session import EngineSession
from xhs_assistant.importers import Candidate,ImageInput

out=Path(sys.argv[1]).resolve()
out.mkdir(parents=True,exist_ok=False)
source=Path(json.loads(Path('artifacts/2c-ctrlregen-001/report.json').read_text(encoding='utf-8'))['input_path'])
runtime=Runtime(out/'data'); engine=EngineSession()
try:
 lib=Library(runtime);p=Production(lib);s=ImageProcessing(lib,runner=engine)
 t=lib.save_track('隔离验证');product=lib.save_product(t,'queue-test')
 lib.import_items(t,[Candidate('note','queue','跨篇验证','隔离样本',images=[ImageInput(str(source))],source_key='queue',fingerprint='queue')])
 drafts=p.create_plan(p.preview(t,product,'boost',None,2))
 settings=s.settings();snapshot=s.submit_checked(t,product,drafts,settings)
 jobs=snapshot['jobs'];before={j['path']:sha(j['path']) for j in jobs}
 engine.prepare()
 def stop_after_start():
  if any(j['state']=='running' for j in s.queue_status([j['id'] for j in jobs])):engine.request_stop()
 s.run(jobs,settings,notify=stop_after_start)
 first=s.queue_status([j['id'] for j in jobs]);pid=engine.process.pid
 assert sorted(j['state'] for j in first)==['cancelled','succeeded']
 second=s.submit_checked(t,product,drafts,settings)
 assert second['skipped']==1 and len(second['jobs'])==1
 engine.prepare();s.run(second['jobs'],settings)
 assert engine.process.pid==pid
 detail=p.detail(t,drafts[0]);settings={**settings,'intensity':.11}
 redo=s.submit(t,drafts[0],detail['draft']['revision'],[detail['slots'][0]['id']],settings)
 engine.prepare();s.run(redo,settings)
 assert engine.process.pid==pid
 results=[]
 for path in sorted((out/'data/jobs').glob('ctrlregen-*/events.jsonl'),key=lambda p:p.stat().st_mtime_ns):
  for line in path.read_text(encoding='utf-8').splitlines():
   try:event=json.loads(line)
   except ValueError:continue
   if event.get('event')=='result':results.append(event)
 assert len(results)==3 and all(e['ok'] for e in results)
 assert [e['payload']['model_reused'] for e in results]==[False,True,True]
 process=engine.process;engine.close();assert process.poll() is not None
 report={'passed':True,'first_queue':first,'retry_skipped':second['skipped'],'same_pid_across_batches':pid,
         'results':results,'originals_unchanged':all(sha(path)==v for path,v in before.items()),
         'engine_closed':process.poll() is not None,'boundary':'真实隔离 CUDA 停止后续、跨批次和参数改变复用；未测试 GPU 并行或画质'}
 assert report['originals_unchanged']
 write_json(out/'report.json',report)
 print(json.dumps({'passed':True,'report':str(out/'report.json')},ensure_ascii=False))
finally:engine.close();runtime.close()
