"""Record actual Chromium events and screencast frames for baseline/current comparison."""
import base64
import argparse
import importlib.util
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from io import BytesIO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image
from playwright.sync_api import sync_playwright
from xhs_assistant.integrations.pointer import move_click

HTML = '''<style>body{margin:0;background:#f4f6f8;font:18px Arial;color:#29344a}
h2,p{margin:25px}button{position:absolute;background:white;border:2px solid #526ee5;border-radius:6px;
color:#29344a;font-size:15px}#a{left:80px;top:150px;width:140px;height:44px}
#b{left:750px;top:440px;width:140px;height:44px}#c{left:750px;top:520px;width:140px;height:44px}
#d{left:120px;top:520px;width:22px;height:22px}#e{left:750px;top:1100px;width:140px;height:44px}
</style><h2>Mouse motion verification</h2><p id="label"></p>
<button id="a">Start</button><button id="b">Long move</button><button id="c">Short move</button>
<button id="d">+</button><button id="e">After scroll</button>
<script>window.events=[];for(const type of ['mousemove','mousedown','mouseup','click'])
document.addEventListener(type,e=>events.push({type:e.type,x:e.clientX,y:e.clientY,
target:e.target.id,time:performance.now()}),true);</script>'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='artifacts/pointer-0.8.12')
    parser.add_argument('--baseline-dir', help='Saved pointer.py and optional pointer_motion.py')
    args = parser.parse_args()
    OUT = ROOT/args.output
    OUT.mkdir(parents=True, exist_ok=True)
    if args.baseline_dir:
        baseline = (ROOT/args.baseline_dir)/'pointer.py'
    else:
        baseline = OUT/'baseline.py'
        baseline.write_bytes(subprocess.check_output(['git', 'show', 'fc09017:xhs_assistant/integrations/pointer.py'], cwd=ROOT))
    spec = importlib.util.spec_from_file_location('xhs_assistant.integrations.pointer_baseline', baseline)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    if args.baseline_dir and (baseline.parent/'pointer_motion.py').exists():
        motion_spec = importlib.util.spec_from_file_location('pointer_motion_baseline', baseline.parent/'pointer_motion.py')
        motion_module = importlib.util.module_from_spec(motion_spec)
        sys.modules[motion_spec.name] = motion_module
        motion_spec.loader.exec_module(motion_module)
        old.plan, old.target_fraction = motion_module.plan, motion_module.target_fraction
    report = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(Path(os.environ['PROGRAMFILES'])/'Google/Chrome/Application/chrome.exe'), headless=True)
        for name, click in [('before', old.move_click), ('after', move_click)]:
            context = browser.new_context(viewport={'width':1000, 'height':650})
            page = context.new_page()
            page.set_content(HTML)
            page.locator('#label').inner_text()
            page.evaluate('(v)=>label.textContent=v', name+' / real browser events')
            frames = []
            cdp = context.new_cdp_session(page)
            def frame(event):
                frames.append((event['metadata']['timestamp'], base64.b64decode(event['data'])))
                cdp.send('Page.screencastFrameAck', {'sessionId':event['sessionId']})
            cdp.on('Page.screencastFrame', frame)
            cdp.send('Page.startScreencast', {'format':'jpeg','quality':80,'maxWidth':1000,'maxHeight':650,'everyNthFrame':1})
            page.wait_for_timeout(200)
            results = []
            for index, target in enumerate('abcde'):
                page.evaluate('events=[]')
                if name == 'after' or args.baseline_dir: click(page, page.locator('#'+target), rng=random.Random(12+index))
                else: click(page, page.locator('#'+target))
                events = page.evaluate('events')
                moves = [e for e in events if e['type']=='mousemove']
                downs = [e for e in events if e['type']=='mousedown']
                ups = [e for e in events if e['type']=='mouseup']
                clicks = [e for e in events if e['type']=='click']
                assert len(downs)==len(ups)==len(clicks)==1 and clicks[0]['target']==target
                results.append({'target':target,'movement_ms':round(moves[-1]['time']-moves[0]['time'],1),
                                'settle_ms':round(downs[0]['time']-moves[-1]['time'],1),
                                'hold_ms':round(ups[0]['time']-downs[0]['time'],1),'events':events})
                page.wait_for_timeout(250)
            cdp.send('Page.stopScreencast')
            context.close()
            images = [Image.open(BytesIO(data)).convert('RGB') for _,data in frames]
            durations = [max(20, round((b[0]-a[0])*1000)) for a,b in zip(frames,frames[1:])]+[700]
            images[0].save(OUT/(name+'.gif'), save_all=True, append_images=images[1:], duration=durations, loop=0)
            report[name] = results
        browser.close()
    (OUT/'events.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (OUT/'comparison.html').write_text('''<!doctype html><meta charset="utf-8"><title>鼠标轨迹对比</title>
<style>body{font:16px system-ui;background:#f5f6fa;padding:24px;color:#26334b}.grid{display:flex;gap:20px}section{width:50%}img{width:100%}</style>
<h1>鼠标轨迹：真实浏览器事件录像</h1><p>左：本次基线　右：改进版；依次点击起点、远处、近处、小按钮，再滚动后点击。
这是本地隔离页面的浏览器画面录制，未上传或发布内容。GIF 帧率受浏览器采样影响；精确事件耗时见 events.json。</p>
<div class="grid"><section><h2>旧版</h2><img src="before.gif"></section><section><h2>新版</h2><img src="after.gif"></section></div>''', encoding='utf-8')
    print(json.dumps({name:[{k:v for k,v in item.items() if k!='events'} for item in rows] for name,rows in report.items()}, indent=2))


if __name__ == '__main__': main()
