"""Render the actual production UI with synthetic data and no external services."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['XHS_OFFLINE_SERVICES']='1'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtCore import QPoint
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
w=MainWindow(Runtime(root/'data'));h=w.library;ui=h.production;p=ui.content_flow.panel
try:
    track,_,product,_=seed(h,root);key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show()
    p.runtime.override,p.runtime.generated_root=fake(root)
    p.generate.click();wait(p.runtime)
    p.candidates['title'].setPlainText('银色耳饰，让日常多一点亮点')
    p.candidates['body'].setPlainText('原来简单的搭配，也能靠耳饰变得特别。\n\n这对不规则银色耳环，线条很灵动，配衬衫、针织衫都很自然。\n\n喜欢不费力的日常搭配，可以试试这一点银色。')
    p.candidates['topics'].setPlainText('日常搭配,银色耳饰,不规则耳环,饰品分享')
    evidence=[]
    for width,height in [(1480,980),(1180,800)]:
        w.resize(width,height)
        for _ in range(12):APP.processEvents()
        for control in (p.generate,p.confirm_generate,p.adopt_images_button,p.stop_button,ui.content_flow.primary,p.candidates['topics']):
            point=control.mapTo(w,QPoint(control.width()-1,control.height()-1))
            assert control.isVisible() and w.rect().contains(point),(control.text() if hasattr(control,'text') else 'topics',point,w.size())
        w.grab().save(str(root/f'{width}x{height}.png'))
        evidence.append(dict(width=w.width(),height=w.height(),body_height=p.candidates['body'].height(),photo_height=p.photo.height()))
    write_json(root/'layout.json',dict(passed=True,source='formal UI, synthetic Codex process',cases=evidence))
finally:w.close();h.close_service()
