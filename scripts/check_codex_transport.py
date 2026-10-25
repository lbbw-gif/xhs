"""Synthetic screenshots for a declined redo after recovered transport notices."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['XHS_OFFLINE_SERVICES']='1'
import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from test_content_thumbnail_sync import opened,generate,redo_current
from test_codex_formal import fake
from test_production_ui import APP,seed,settle
from xhs_assistant.storage import write_json

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
with opened(root/'data') as (w,h,ui,p):
    t,_,product,_=seed(h,root);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents();generate(p,root)
    p.runtime.override,p.runtime.generated_root=fake(root,'reconnect_needs_input');redo_current(p)
    assert p.batch['state']=='needs_input' and '未调用图像工具' in p.flow.message.text()
    for width,height in [(2560,1392),(1480,980),(1180,800)]:
        w.resize(width,height)
        for _ in range(8):APP.processEvents()
        assert 'Reconnecting' not in p.status_label.text() and not p.flow.primary.isEnabled()
        w.grab().save(str(root/f'needs-input-{width}x{height}.png'))
    write_json(root/'layout.json',dict(passed=True,ai_requests=0,browser_requests=0,synthetic=True))
