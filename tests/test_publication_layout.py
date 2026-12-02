import json
from PySide6.QtGui import QFont, QFontDatabase
from test_image_processing import scene
from test_caopanshou_publication import ready as approve
from tests.test_production_ui import APP,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.review import Review


def test_publication_history_layout_filters_and_directory_change(scene,tmp_path):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei',10))
    approve(scene);_,lib,_,_,track,key,_=scene
    account={'base_url':'http://127.0.0.1:54345','sequence':4,'profile_id':'legacy-profile-only',
             'account_id':'offline-account','account_name':'离线示例账号'}
    w=MainWindow(scene[0]);h=w.library
    try:
        settle(h);h.refresh_all(track);settle(h)
        w.show()
        snapshot=Review(lib).preview(track,key)['snapshot'];snapshot['account']=account
        def add(c):
            c.execute('INSERT INTO browser_fill_attempts VALUES (?,?,?,?,?,?,?,?,?)',
                ('layout-success',key,json.dumps(snapshot),'filled','发布结果：succeeded','离线示例','{}','2026-10-02T10:38:00+00:00','2026-10-02T10:38:01+00:00'))
            c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                ('layout-success',key,'succeeded',json.dumps({'note_id':'0123456789abcdef01234567','message':'离线示例回执'}),'2026-10-02T10:38:00+00:00'))
        lib.db.submit(add).result()
        assert h.navigate('发布记录')
        page = h.publication_history
        assert page.table.rowCount() == 1
        assert [page.table.horizontalHeaderItem(i).text() for i in range(page.table.columnCount())] == [
            '提交时间', '结果', '笔记标题', '商品 ID', '商品', '账号']
        assert page.search.placeholderText() == '商品 ID、标题、商品或账号'
        assert '离线示例账号' in page.detail.toPlainText() and '窗口' not in page.detail.toPlainText()
        page.search.setText('离线示例账号')
        page.refresh()
        assert page.table.rowCount() == 1
        page.search.setText('legacy-profile-only')
        page.refresh()
        assert page.table.rowCount() == 0
        page.search.clear()
        lib.db.submit(lambda c: c.execute(
            "INSERT INTO publication_records VALUES ('layout-uncertain', ?, 'uncertain', '{}', '2026-10-02')",
            (key,))).result()
        page.state.setCurrentIndex(page.state.findData('uncertain'))
        assert page.table.rowCount() == 1 and page.table.item(0, 1).text() == '待核实'
        assert page.detail.isReadOnly()
        page.state.setCurrentIndex(page.state.findData('succeeded'))
        for width in (1440,1180):
            w.resize(width,900);APP.processEvents()
            assert w.grab().save(str(tmp_path/f'records-{width}.png'))
        other=lib.save_track('另一个赛道');h.refresh_all(other);settle(h)
        assert not h.publication_history.records and not h.publication_history.copy_product.isEnabled()
        (tmp_path/'new-data').mkdir();h.use_directory(str(tmp_path/'new-data'));settle(h)
        assert h.navigation.current == '发布记录' and h.publication_history.context == (str(h.service.root), None)
        assert not h.publication_history.records and not h.publication_history.export_button.isEnabled()
    finally:settle(h);w.close();h.close_service()
