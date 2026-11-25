import pytest
from tests.test_production_ui import seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.production import Production
from xhs_assistant.review import Review
from xhs_assistant.storage import Runtime


@pytest.mark.parametrize('search_current_only', [False, True], ids=['next-task-visible', 'only-current-visible'])
def test_finish_follows_the_visible_task_list(tmp_path, monkeypatch, search_current_only):
    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    ui = host.production
    try:
        track, _, product_id, _ = seed(host, tmp_path)
        keys = ui.service.create_plan(ui.service.preview(track, product_id, 'boost', None, 2))
        done = set()
        list_drafts = Production.list_drafts

        def records(service, *args, **kwargs):
            result = list_drafts(service, *args, **kwargs)
            for record in result:
                if record['id'] in done:
                    record['task_category'] = '待发布'
            return result

        def finish_review(self, track_id, key, image_revision, copy_revision, product, *, live_motion):
            assert track_id == track and product['id'] == product_id
            assert live_motion == expected_motion
            done.add(key)

        monkeypatch.setattr(Production, 'list_drafts', records)
        monkeypatch.setattr(Review, 'finish', finish_review)
        ui.reload(keys[0])
        settle(host)
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('制作中'))
        settle(host)
        if search_current_only:
            ui.search.setText(keys[0])
            settle(host)
            assert ui.tasks.count() == 1
        expected_motion = ui.content_flow.live_motion.currentText()
        ui.content_flow.finish(dict(ui.detail['draft']))
        settle(host)
        expected_category, expected_key = ('待发布', keys[0]) if search_current_only else ('制作中', keys[1])
        assert ui.task_filter.currentData() == expected_category, ui.content_flow.message.text()
        assert ui.tasks.count() == 1 and ui.copy.key == expected_key
        assert ui.detail['draft']['id'] == expected_key
        assert done == {keys[0]}

        ui.search.clear()
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('制作中'))
        settle(host)
        assert ui.tasks.count() == 1 and ui.copy.key == keys[1]
        assert ui.detail['draft']['id'] == keys[1]
        assert not ui.content_flow.state['review']
        expected_motion = ui.content_flow.live_motion.currentText()
        ui.content_flow.finish(dict(ui.detail['draft']))
        settle(host)
        assert ui.task_filter.currentData() == '待发布' and ui.tasks.count() == 2
        assert done == set(keys)
    finally:
        window.close()
        host.close_service()
