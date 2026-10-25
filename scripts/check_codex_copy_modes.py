"""Render actual original/comparison/final states with synthetic, offline-only data."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['XHS_OFFLINE_SERVICES']='1'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
w=MainWindow(Runtime(root/'data'));h=w.library;ui=h.production
try:
    t,_,product,_=seed(h,root);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();p=ui.content_flow.panel
    def capture(mode):
        for width,height in [(1480,980),(1180,800)]:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            p.paint();assert p.copy_mode==mode
            assert p.candidates['body'].isVisible()==(mode=='compare')
            w.grab().save(str(root/f'{mode}-{width}x{height}.png'))
    capture('original')
    p.runtime.override,p.runtime.generated_root=fake(root)
    p.generate.click();wait(p.runtime);capture('compare')
    p.jobs.adopt_copy(p.batch['id'],p.candidate);ui.copy.switch_task();p.refresh();capture('final')
    write_json(root/'layout.json',dict(passed=True,modes=['original','compare','final'],sizes=[[1480,980],[1180,800]],ai_requests=0))
finally:w.close();h.close_service()
