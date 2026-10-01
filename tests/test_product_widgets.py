import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog
from PIL import Image
from xhs_assistant.library_ui import ProductEditor
from xhs_assistant.product_widgets import ProductComboBox, PRODUCT_ROLE

APP = QApplication.instance() or QApplication([])


def test_multi_image_append_order_cancel_and_save(tmp_path, monkeypatch):
    paths = []
    for i in range(3):
        path = tmp_path / f'{i}.png'
        Image.new('RGB', (40, 60), 'blue').save(path); paths.append(str(path))
    dialog = ProductEditor(None)
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a: (paths, ''))
    dialog.add()
    assert [str(p) for p in dialog.paths] == paths
    assert len(dialog.images) == dialog.gallery.count() == 3
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a: ([], ''))
    dialog.add()
    assert len(dialog.images) == 3
    dialog.gallery.setCurrentRow(2); dialog.move(-1)
    dialog.identifier.setText('multi'); dialog.submit()
    assert dialog.payload['images'] == dialog.images
    assert [str(p) for p in dialog.paths] == [paths[0], paths[2], paths[1]]


def test_product_selector_search_identity_and_cancel(tmp_path):
    box = ProductComboBox()
    for key, name in [('id-a', '珍珠耳环'), ('id-b', '珍珠耳环'), ('id-c', '银色耳钉')]:
        box.addItem(name, key)
        box.setItemData(box.count()-1, dict(name=name, external_id=key, paths=[]), PRODUCT_ROLE)
    box.show(); box.showPopup(); APP.processEvents()
    box.search.setText('id-b')
    assert box.results.count() == 1
    box.choose(box.results.item(0))
    assert box.currentData() == 'id-b'
    box.showPopup(); box.search.setText('不存在')
    assert box.results.count() == 0 and box.empty.isVisible()
    box.hidePopup()
    assert box.currentData() == 'id-b'
    box.clear(); box.showPopup()
    assert box.results.count() == 0
    box.hidePopup(); box.close()


def test_library_strip_and_selector_refresh(tmp_path):
    import time
    from PySide6.QtGui import QFontDatabase, QFont
    from pathlib import Path
    from xhs_assistant.app import MainWindow
    from xhs_assistant.storage import Runtime
    from xhs_assistant.importers import ImageInput
    old_font = APP.font()
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families: APP.setFont(QFont(families[0], 10))
    window = MainWindow(Runtime(tmp_path/'data')); host = window.library
    def settle():
        end = time.monotonic()+10
        while host.future is not None and time.monotonic() < end:
            APP.processEvents(); time.sleep(.01)
        APP.processEvents(); assert host.future is None
    try:
        settle(); track = host.service.save_track('隔离布局检查')
        photos = []
        for i, color in enumerate(['#7986a1', '#c6a880', '#7b9f99', '#b9909b', '#9390b8', '#789ab0']):
            path = tmp_path/f'图片{i}.png'
            Image.new('RGB', (100, 140), color).save(path); photos.append(ImageInput(str(path)))
        key = host.service.save_product(track, '000012345678901234', name='韩式杏叶珍珠耳钩耳环女小众高级感花朵耳钉', images=photos)
        host.service.save_product(track, '00002', name='优雅白色珍珠耳环')
        host.refresh_all(track); settle()
        window.resize(1180, 800); window.show(); host.navigate('商品库'); APP.processEvents()
        item = next(host.product_list.item(i) for i in range(host.product_list.count()) if host.product_list.item(i).data(Qt.UserRole)['id'] == key)
        assert len(item.data(PRODUCT_ROLE)['paths']) == 6
        host.product_list.setCurrentItem(item); APP.processEvents()
        assert host.product_gallery.count() == 6
        window.grab().save(str(tmp_path/'商品库.png'))
        host.navigate('任务编排'); APP.processEvents()
        box = host.production.products
        box.setCurrentIndex(box.findData(key)); APP.processEvents()
        assert len(box.currentData(PRODUCT_ROLE)['paths']) == 6
        window.grab().save(str(tmp_path/'任务编排.png'))
        box.showPopup(); APP.processEvents()
        box.popup.grab().save(str(tmp_path/'商品选择.png')); box.hidePopup()
        print('布局截图：', tmp_path)
    finally:
        window.close(); host.close_service(); APP.setFont(old_font)
