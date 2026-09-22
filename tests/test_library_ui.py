import os,time,json
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QInputDialog,QFileDialog,QDialog,QMessageBox
from PySide6.QtCore import Qt
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.library_ui import ProductEditor,ImportPreview
from xhs_assistant.importers import Candidate,ImageInput
from PIL import Image

APP=QApplication.instance() or QApplication([])

def settle(widget):
    end=time.monotonic()+8
    while widget.future is not None and time.monotonic()<end:
        APP.processEvents();time.sleep(.01)
    APP.processEvents();assert widget.future is None

def test_library_ui_track_product_note_and_directory_isolation(tmp_path,monkeypatch):
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        window.show();settle(w)
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('耳饰',True))
        w.add_track();settle(w);track=w.current_track();assert w.tracks.currentText()=='耳饰'
        photo=tmp_path/'商品.png';Image.new('RGB',(40,50),'blue').save(photo)
        def edit_exec(dialog):
            dialog.identifier.setText('00001');dialog.name.setText('测试耳饰')
            dialog.images=[ImageInput(str(photo))];dialog.paths=[photo];dialog.submit()
            settle(w)
            return QDialog.Accepted
        monkeypatch.setattr(ProductEditor,'exec',edit_exec)
        w.new_product();settle(w)
        assert w.product_list.count()==1 and '测试耳饰' in w.product_list.item(0).text()
        w.product_list.setCurrentRow(0);assert w.product_gallery.count()==1
        monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
        monkeypatch.setattr(ImportPreview,'exec',lambda *a:QDialog.Accepted)
        candidate=Candidate('note','n1','标题','正文','话题',images=[ImageInput(str(photo))],source_key='n1',fingerprint='test-version')
        w.confirm_import(track,[candidate]);settle(w)
        assert w.note_list.count()==1
        w.tabs.setCurrentIndex(1);w.note_list.setCurrentRow(0);settle(w)
        assert '正文' in w.note_text.toPlainText() and w.note_gallery.count()==1
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('项链',True))
        w.add_track();settle(w)
        assert w.product_list.count()==0 and w.note_list.count()==0
        w.tracks.setCurrentIndex(w.tracks.findData(track));settle(w)
        assert w.product_list.count()==1 and w.note_list.count()==1
    finally:window.close();w.close_service()

def test_product_editor_order_and_missing_id(tmp_path):
    pic1=tmp_path/'1.png';pic2=tmp_path/'2.png'
    Image.new('RGB',(10,10),'red').save(pic1);Image.new('RGB',(10,10),'blue').save(pic2)
    d=ProductEditor(None,{'images':json.dumps(['a','b'])},[pic1,pic2])
    d.submit();assert d.payload is None and d.error.text()
    d.identifier.setText('0002');d.gallery.setCurrentRow(1);d.move(-1)
    assert d.images==['b','a'] and d.paths==[pic2,pic1]
    d.submit();assert d.payload['images']==['b','a']
