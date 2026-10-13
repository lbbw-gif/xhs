import pytest
from xhs_assistant.title_policy import count_title


@pytest.mark.parametrize('title,expected', [('中'*20,20),('a'*40,20),('a'*41,20.5),
    ('中文Ab12!? ',5.5),('，！',2),('😊',2),('🤍',2),('❤️',2),('👍🏽',2),
    ('👩‍💻',2),('👨‍👩‍👧‍👦',2),('🇨🇳',2),('1️⃣',2),('𠀀',1),('',0)])
def test_matches_existing_bianpaitai_rules(title,expected):
    assert count_title(title)==expected




def test_plan_warning_and_editor_count_before_publishing(tmp_path):
    from tests.test_production_ui import APP,seed,settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.storage import Runtime
    from xhs_assistant.production_ui import PlanPreview
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;p=host.production
    try:
        track,_,product,_=seed(host,tmp_path)
        host.service.db.submit(lambda c:c.execute('UPDATE note_versions SET title=?',('中'*21,))).result()
        preview=p.service.preview(track,product,'boost',None,1)
        dialog=PlanPreview(p,preview)
        assert '21/20' in dialog.title_warning.text() and '超限' in dialog.tasks.item(0).text()
        key=p.service.create_plan(preview)[0];p.reload(key);settle(host)
        assert '21/20' in p.copy.title_count.text()
        p.copy.editors['title'].setPlainText('a'*41)
        assert '20.5/20' in p.copy.title_count.text()
        p.copy.editors['title'].setPlainText('已修改的标题')
        assert '超限' not in p.copy.title_count.text()
        dialog.close()
    finally:settle(host);window.close();host.close_service()
