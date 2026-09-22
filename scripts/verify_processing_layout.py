"""Inspect processing controls on an isolated, already processed sample."""
import argparse
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json

p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
app=QApplication([]);w=MainWindow(Runtime(a.data));host=w.library;ui=host.production
def settle():
    end=time.monotonic()+10
    while host.future is not None and time.monotonic()<end:app.processEvents();time.sleep(.02)
    app.processEvents();assert host.future is None
try:
    w.showMaximized();settle();host.tabs.setCurrentWidget(ui)
    job=host.service.query('SELECT * FROM image_jobs ORDER BY rowid DESC LIMIT 1')[0]
    ui.reload(job['draft_id']);settle()
    ui.gallery.setCurrentRow(next(i for i,s in enumerate(ui.active_slots()) if s['id']==job['slot_id']))
    assert ui.processing.records
    sizes=[]
    for label,size in [('maximized',None),('restored',(1180,800)),('minimum',(940,650))]:
        if size:w.showNormal();w.resize(*size)
        app.processEvents()
        for widget in [ui.copy.generate_button,ui.tasks]:
            assert widget.isVisible() and w.rect().contains(widget.mapTo(w,widget.rect().bottomRight()))
        ui.image_scroll.ensureWidgetVisible(ui.processing.message);app.processEvents()
        assert ui.image_scroll.viewport().rect().contains(ui.processing.message.mapTo(ui.image_scroll.viewport(),ui.processing.message.rect().bottomLeft()))
        assert w.grab().save(str(a.output/(label+'.png')))
        sizes.append([label,w.width(),w.height()])
    w.showMaximized();app.processEvents();ui.processing.preview(True);app.processEvents()
    assert w.grab().save(str(a.output/'processed.png'))
    ui.processing.show_status();app.processEvents()
    assert ui.large_preview.comparison
    ui.large_preview.begin_compare();app.processEvents()
    assert w.grab().save(str(a.output/'hold-original.png'))
    ui.large_preview.end_compare();app.processEvents()
    assert w.grab().save(str(a.output/'release-result.png'))
    write_json(a.output/'report.json',{'passed':True,'sizes':sizes,'boundary':'隔离样本布局，不调用模型或发布'})
finally:w.close();host.close_service()
