"""Visual/pixel evidence for candidate and thumbnail sync; only synthetic files."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['XHS_OFFLINE_SERVICES']='1'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from xhs_assistant.storage import write_json
from test_production_ui import APP,seed,settle
from test_content_thumbnail_sync import opened,generate,redo_current,assert_selected_matches

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
states=[]
with opened(root/'data') as (w,h,ui,p):
    t,_,product,_=seed(h,root);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents();generate(p,root);p.gallery.setCurrentRow(1)
    def capture(name):
        states.append(name)
        for width,height in [(2560,1392),(1480,980),(1180,800)]:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            assert_selected_matches(p,p.image_views[p.selected_slot()['id']]['after'])
            w.grab().save(str(root/f'{name}-{width}x{height}.png'))
    first=p.versions.currentData();capture('01-first-generation')
    redo_current(p);capture('02-redo');redo_current(p);latest=p.versions.currentData();capture('03-second-redo')
    p.versions.setCurrentIndex(p.versions.findData(first));capture('04-history')
    p.versions.setCurrentIndex(0);capture('05-current-original')
    p.versions.setCurrentIndex(p.versions.findData(latest));capture('06-latest')
    write_json(root/'layout.json',dict(passed=True,states=states,ai_requests=0,browser_requests=0,synthetic=True))
