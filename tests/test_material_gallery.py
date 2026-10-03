from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QColor, QFontDatabase, QFont
from tests.test_production_ui import APP, seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.material_ui import MaterialDialog
from xhs_assistant.material_sampling import MaterialSampling


def test_image_comparison_uses_space_and_scrolls(tmp_path):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        keys=MaterialSampling(p.service).create(track,product,'boost',None,1)['keys']
        p.reload(keys[0]);settle(h)
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        APP.setFont(QFont('Microsoft YaHei',10))
        d=MaterialDialog(p,'images')
        paths=[]
        for i,(width,height) in enumerate(((600,900),(900,600),(600,800))):
            image=QImage(width,height,QImage.Format_RGB32);image.fill(QColor('#b9d9d0'))
            from PySide6.QtGui import QPainter,QPen
            painter=QPainter(image);painter.setPen(QPen(QColor('#235c55'),16));painter.drawRect(10,10,width-20,height-20)
            painter.setFont(QFont('Microsoft YaHei',40));painter.drawText(image.rect(),Qt.AlignCenter,str(i+1));painter.end()
            path=tmp_path/f'image-{i}.png';image.save(str(path));paths.append(path)
        d.show();d.resize(1060,740);APP.processEvents()
        for column in d.columns:column['images'].set_images(paths)
        APP.processEvents();APP.processEvents()
        for column in d.columns:
            g=column['images'];assert g.height()>400
            assert g.iconSize().height()>150
            assert g.horizontalScrollBar().maximum()==0
            for i in range(3):assert g.viewport().rect().contains(g.visualItemRect(g.item(i)))
        assert d.grab().save(str(tmp_path/'comparison.png'))
        d.resize(800,600);APP.processEvents()
        for column in d.columns:
            g=column['images'];g.set_images(paths*4);APP.processEvents()
            g.scrollToItem(g.item(11));APP.processEvents()
            assert g.viewport().rect().intersects(g.visualItemRect(g.item(11)))
            assert g.horizontalScrollBar().maximum()==0
        assert d.rect().contains(d.adopt_button.mapTo(d,d.adopt_button.rect().center()))
        d.reject()
    finally:w.close();h.close_service()
