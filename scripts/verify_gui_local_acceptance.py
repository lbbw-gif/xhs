"""Explicit local GUI acceptance: synthetic image, real installed engine, fake AI."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library, sha
from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.ai_settings import AISettings
from xhs_assistant.ai_client import DEFAULT_CONFIG

out = Path(sys.argv[1]).resolve(); out.mkdir(parents=True, exist_ok=False)
app = QApplication([])
def settle(host, timeout=20):
    end = time.monotonic()+timeout
    while host.future is not None and time.monotonic()<end:
        app.processEvents(); time.sleep(.02)
    app.processEvents(); assert host.future is None

w = MainWindow(Runtime(out/'data')); h=w.library; p=h.production
try:
    settle(h)
    source = out/'synthetic.png'
    image = Image.new('RGB',(512,512),'#dbe9e1'); draw=ImageDraw.Draw(image)
    draw.ellipse((100,80,410,390),fill='#e8b259',outline='#445566',width=8)
    draw.rectangle((80,410,440,450),fill='#356780');image.save(source)
    before=sha(source)
    track=h.service.save_track('本地验收'); product=h.service.save_product(track,'LOCAL-ONLY',name='合成样本')
    h.service.import_items(track,[Candidate('note','local','本地标题','本地原文',images=[ImageInput(str(source))],source_key='local',fingerprint='local')])
    key=p.service.create_plan(p.service.preview(track,product,'boost',None,1))[0]
    initial=p.service.detail(track,key)
    p.service.import_images(track,key,initial['draft']['revision'],[ImageInput(str(source))],
                            [initial['slots'][0]['id']])
    h.refresh_all(track);settle(h);p.reload(key);settle(h)
    w.showMaximized();h.navigate('任务编排');app.processEvents()
    p.copy.editors['body'].setPlainText('图片处理期间保留的正文');assert p.flush_copy()
    p.tasks.item(0).setCheckState(Qt.Checked);assert p.processing.start.isEnabled()
    p.processing.start.click();settle(h)
    end=time.monotonic()+600
    while p.processing.running and time.monotonic()<end:
        app.processEvents();time.sleep(.05)
    assert not p.processing.running, '本地图片引擎超时'
    settle(h)
    jobs=p.processing.service.jobs(track,key);assert len(jobs)==1 and jobs[0]['state']=='succeeded', jobs
    detail=p.service.detail(track,key);slot=detail['slots'][0]
    assert slot['adopted_version_id']==jobs[0]['output_version']
    result=Path(slot['path']);Image.open(result).verify()
    assert sha(source)==before
    assert p.copy.editors['body'].toPlainText()=='图片处理期间保留的正文'
    p.gallery.setCurrentRow(0);app.processEvents()
    original_version=next(v['id'] for v in slot['versions'] if v['id']!=jobs[0]['output_version'])
    p.versions.setCurrentIndex(p.versions.findData(original_version));p.adopt();settle(h)
    assert p.service.detail(track,key)['slots'][0]['adopted_version_id']==original_version
    p.versions.setCurrentIndex(p.versions.findData(jobs[0]['output_version']));p.adopt();settle(h)
    AISettings(h.runtime.root).save({**DEFAULT_CONFIG,'api_key':'synthetic-only'})
    original_run=Copywriting.run_job
    class FakeAI:
        def rewrite(self,*args):return '本地模拟候选标题'
    def offline_run(service,*args):return original_run(service,*args,client=FakeAI())
    for f,check in p.copy.fields.items():check.setChecked(f=='title')
    with patch.object(Copywriting,'run_job',offline_run):
        p.copy.generate();end=time.monotonic()+20
        while p.copy.future is not None and time.monotonic()<end:app.processEvents();time.sleep(.02)
        assert p.copy.future is None
    assert p.copy.editors['title'].toPlainText()!='本地模拟候选标题'
    p.copy.adopt_candidate();assert p.copy.editors['title'].toPlainText()=='本地模拟候选标题'
    assert p.copy.editors['body'].toPlainText()=='图片处理期间保留的正文'
    assert p.flush_copy();assert w.grab().save(str(out/'gui.png'))
    archive=out/'backup.zip';h.service.backup(archive)
    w.close();h.close_service()
    w=MainWindow(Runtime(out/'data'));h=w.library;p=h.production;settle(h)
    h.refresh_all(track);settle(h);p.reload(key);settle(h)
    assert p.copy.editors['title'].toPlainText()=='本地模拟候选标题'
    assert p.copy.editors['body'].toPlainText()=='图片处理期间保留的正文'
    assert p.service.detail(track,key)['slots'][0]['adopted_version_id']==jobs[0]['output_version']
    Library.restore(archive,out/'restored');r=Runtime(out/'restored')
    try:
        lib=Library(r);assert Copywriting(lib).get(track,key)['current']['title']=='本地模拟候选标题'
        assert sha(out/'restored'/result.relative_to(out/'data'))==sha(result)
    finally:r.close()
    report=dict(passed=True,real_engine=True,mock_ai=True,original_unchanged=sha(source)==before,
                version_restore=True,reopen=True,backup_restore=True,output=str(result),
                boundary='合成样本本地引擎与GUI链路；不验证商品保真、AI服务商或平台')
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))
finally:
    if p.processing.running:p.processing.stop_queue();p.processing.future.result(timeout=600);p.processing.poll()
    w.close();h.close_service()
