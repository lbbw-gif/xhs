from test_production_ui import seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime


def test_product_selection_survives_refresh_tracks_restart_and_deletion(tmp_path):
    root=tmp_path/'data';window=MainWindow(Runtime(root));host=window.library;ui=host.production
    try:
        track,other,first,_=seed(host,tmp_path)
        second=host.service.save_product(track,'second',name='同名商品')
        other_product=host.service.save_product(other,'other',name='同名商品')
        host.refresh_all(track);settle(host)
        ui.products.setCurrentIndex(ui.products.findData(second));settle(host)
        assert host.service.db.get('last_content_product:'+track)==second
        host.refresh();settle(host);assert ui.products.currentData()==second
        host.tracks.setCurrentIndex(host.tracks.findData(other));settle(host)
        assert ui.products.currentData()==other_product
        host.tracks.setCurrentIndex(host.tracks.findData(track));settle(host)
        assert ui.products.currentData()==second
    finally:window.close();host.close_service()
    window=MainWindow(Runtime(root));host=window.library;ui=host.production
    try:
        settle(host);host.refresh_all(track);settle(host)
        assert ui.products.currentData()==second
        host.service.delete_product(track,second)
        host.refresh();settle(host)
        assert ui.products.currentData()==first
        assert host.service.db.get('last_content_product:'+track)==first
    finally:window.close();host.close_service()


def test_failed_copy_save_does_not_remember_rejected_product(tmp_path,monkeypatch):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    try:
        track,_,first,_=seed(host,tmp_path)
        second=host.service.save_product(track,'second',name='第二件商品')
        host.refresh();settle(host)
        ui.products.setCurrentIndex(ui.products.findData(first));settle(host)
        with monkeypatch.context() as patch:
            patch.setattr(ui,'flush_copy',lambda:False)
            ui.products.setCurrentIndex(ui.products.findData(second))
            assert ui.products.currentData()==first
            assert host.service.db.get('last_content_product:'+track)==first
    finally:window.close();host.close_service()
