import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, PngImagePlugin
from xhs_assistant.integrations.cleaner import completed_results
from xhs_assistant.storage import write_json

parser = argparse.ArgumentParser(description="旧图片处理 worker 独立样本协议验证；仅 metadata 模式")
parser.add_argument("--exe", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
root = args.output.resolve()
if root.exists(): parser.error("输出目录必须尚不存在")
root.mkdir(parents=True)
requests = []
originals = {}
for n in range(2):
    source = root / f"样本-{n+1}.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("Software", "OpenAI test fixture")
    Image.new("RGB", (64,64), (40+n*70,80,150)).save(source, pnginfo=info)
    originals[source] = hashlib.sha256(source.read_bytes()).hexdigest()
    requests.append({"task_id":str(uuid4()), "input_path":str(source), "output_dir":str(root/'output'),
                     "mode":"metadata", "generate_report":True, "score_synthid":False})
requests.append({"task_id":str(uuid4()), "input_path":str(root/'missing.png'),
                 "output_dir":str(root/'output'), "mode":"metadata", "generate_report":True})
request_file=root/'request.json'
write_json(request_file, {"requests":requests})
env=os.environ.copy()
env['LOCALAPPDATA']=str(root/'isolated-localappdata')
try:
    result=subprocess.run([str(args.exe.resolve()),'--worker','--batch-request',str(request_file)],
        capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=120,env=env,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    (root/'worker.stdout.jsonl').write_text(result.stdout,encoding='utf-8')
    (root/'worker.stderr.txt').write_text(result.stderr,encoding='utf-8')
    results=completed_results(result.stdout,{r['task_id'] for r in requests})
    good=[]
    for request in requests[:2]:
        item=results[request['task_id']]
        output=Path(item.get('output_path') or '')
        passed=item['task_status']=='succeeded' and output.is_file()
        if passed:
            with Image.open(request['input_path']) as original, Image.open(output) as cleaned:
                passed=original.size==cleaned.size and original.tobytes()==cleaned.tobytes()
        good.append(passed)
    unchanged=all(hashlib.sha256(p.read_bytes()).hexdigest()==v for p,v in originals.items())
    failed_case=results[requests[-1]['task_id']]['task_status']=='failed'
    report={'passed':all(good) and unchanged and failed_case,'worker_exit_code':result.returncode,
            'success_samples':sum(good),'failure_sample_recognized':failed_case,'originals_unchanged':unchanged,
            'boundary':'metadata 模式真实进程验证；不证明 CtrlRegen 像素处理、图片保真或暗水印去除效果'}
except Exception as exc:
    report={'passed':False,'error_type':type(exc).__name__,'error':str(exc)}
write_json(root/'probe.json',report)
print(report)
raise SystemExit(0 if report['passed'] else 1)
