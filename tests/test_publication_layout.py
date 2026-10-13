import json
from pathlib import Path
from PySide6.QtWidgets import QPushButton
from PySide6.QtGui import QFont, QFontDatabase
from test_image_processing import scene
from test_caopanshou_publication import ready as approve
from tests.test_production_ui import APP,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.review import Review


def test_publication_layout_and_directory_change_clear_history(scene,tmp_path):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei',10))
    approve(scene);_,lib,_,_,track,key,_=scene
    lib.bind_track_browsers(track,[4])
    account={'base_url':'http://127.0.0.1:54345','sequence':4,'profile_id':'offline',
             'account_id':'offline-account','account_name':'离线示例账号'}
    w=MainWindow(scene[0]);h=w.library;p=h.production
    try:
        settle(h);h.refresh_all(track);settle(h)
        p.task_filter.setCurrentIndex(p.task_filter.findData('待发布'));settle(h);p.reload(key);settle(h)
        w.show();h.navigate('发布笔记');p.browser.bound_account=account;h.publish_workspace.refresh()
        for width in (1440,1180):
            w.resize(width,900);APP.processEvents()
            assert h.publish_workspace.width()>500 and p.browser.start.isEnabled()
            assert '发布当前笔记' in p.browser.start.text()
            for b in p.browser.findChildren(QPushButton):
                if b.isVisible():assert b.width()>=b.minimumSizeHint().width()
            assert w.grab().save(str(tmp_path/f'publish-{width}.png'))
        snapshot=Review(lib).preview(track,key)['snapshot'];snapshot['account']=account
        def add(c):
            c.execute('INSERT INTO browser_fill_attempts VALUES (?,?,?,?,?,?,?,?,?)',
                ('layout-success',key,json.dumps(snapshot),'filled','发布结果：succeeded','离线示例','{}','2026-10-02T10:38:00+00:00','2026-10-02T10:38:01+00:00'))
            c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                ('layout-success',key,'succeeded',json.dumps({'note_id':'0123456789abcdef01234567','message':'离线示例回执'}),'2026-10-02T10:38:00+00:00'))
        lib.db.submit(add).result()
        h.navigate('发布记录');assert h.publication_history.table.rowCount()==1
        for width in (1440,1180):
            w.resize(width,900);APP.processEvents()
            assert w.grab().save(str(tmp_path/f'records-{width}.png'))
        other=lib.save_track('另一个赛道');h.refresh_all(other);settle(h);h.publication_history.refresh()
        assert not h.publication_history.records and not h.publication_history.copy_product.isEnabled()
        (tmp_path/'new-data').mkdir();h.use_directory(str(tmp_path/'new-data'));settle(h)
        h.navigate('发布记录');assert not h.publication_history.records and not h.publication_history.export_button.isEnabled()
        assert p.browser.bound_account is None
    finally:settle(h);w.close();h.close_service()
