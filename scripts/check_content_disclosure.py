"""Render optional feedback with synthetic images and a fake offline AI adapter."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['XHS_OFFLINE_SERVICES']='1'
import sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PIL import Image,ImageDraw
from PySide6.QtGui import QFont,QFontDatabase
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.importers import ImageInput

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
w=MainWindow(Runtime(root/'data'));h=w.library;ui=h.production
try:
    t,_,product,_=seed(h,root);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();p=ui.content_flow.panel
    samples=[]
    for i,color in enumerate(['#d7dbd1','#e1d5c7','#e6dcd5','#d4dce3','#e6dfc9']):
        path=root/f'sample-{i}.png';im=Image.new('RGB',(600,800),color);d=ImageDraw.Draw(im)
        d.ellipse((155,260,260,410),outline='#ae9262',width=12);d.ellipse((340,260,445,410),outline='#ae9262',width=12)
        d.text((210,650),f'OFFLINE SAMPLE {i+1}',fill='#3d454c');im.save(path);samples.append(ImageInput(str(path)))
    ui.edit('import_images',samples,None);settle(h)
    def capture(name):
        for width,height in [(1480,980),(1180,800)]:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            for row in range(p.gallery.count()):
                picture,label=p.gallery.itemDelegate().regions(p.gallery.visualItemRect(p.gallery.item(row)))
                assert picture.bottom()<label.top() and label.bottom()<p.gallery.viewport().height()
            assert p.photo.height()>=140
            w.grab().save(str(root/f'{name}-{width}x{height}.png'))
    p.gallery.setCurrentRow(2);capture('initial')
    assert p.copy_feedback_panel.isHidden() and p.image_feedback_panel.isHidden()
    p.runtime.override,p.runtime.generated_root=fake(root)
    p.generate.click();wait(p.runtime);capture('copy-collapsed')
    p.copy_feedback_toggle.click();p.feedback.setText('更口语，保留原来的开头');capture('copy-expanded')
    p.copy_feedback_toggle.click();p.jobs.adopt_copy(p.batch['id'],p.candidate);ui.copy.switch_task();p.refresh()
    slot=p.selected_slot()['id'];p.runtime.start(p.batch['id'],'image',slot=slot);wait(p.runtime);capture('image-collapsed')
    p.image_feedback_toggle.click();p.image_feedback.setText('耳饰缩小一点，保留背景');p.save_image_feedback();p.redo.click();capture('image-expanded')
    p.image_feedback_toggle.click();capture('image-collapsed-with-edits')
    write_json(root/'layout.json',dict(passed=True,synthetic=True,ai_requests=0,browser_requests=0))
finally:w.close();h.close_service()
