from PySide6.QtWidgets import QPlainTextEdit
from xhs_assistant.copy_diff import REVIEW, changed_ranges, paint_pair, review_ranges
from xhs_assistant.copy_ui import CompareDialog
from test_production_ui import APP, seed, settle


def test_graphemes_and_partial_fields():
    assert changed_ranges('一样','一样') == ([], [])
    assert changed_ranges('甲乙','甲新乙') == ([], [(1,2)])
    assert changed_ranges('甲新乙','甲乙') == ([(1,2)], [])
    before='甲👩🏻‍💻乙'; after='甲✨乙'
    removed,added=changed_ranges(before,after)
    assert removed == [(1, len(before.encode('utf-16-le'))//2-1)]
    assert added == [(1,2)]
    assert changed_ranges('a\nb','a\n新增\nb') == ([],[(2,5)])
    left=QPlainTextEdit('甲👩🏻‍💻乙'); right=QPlainTextEdit('甲✨乙')
    paint_pair(left,right)
    assert left.extraSelections()[0].cursor.selectedText() == '👩🏻‍💻'
    assert left.toPlainText() == before
    paint_pair(left,right,False); assert not left.extraSelections()
    dialog=CompareDialog(None,{}, {'title':'标题','body':'原文','topics':'旧话题'}, {'title':'新标题'})
    assert not dialog.columns[0]['body'].extraSelections()
    assert dialog.columns[1]['title'].extraSelections()
    dialog.close();left.close();right.close()


def test_inline_diff_does_not_change_saved_text(tmp_path):
    from xhs_assistant.app import MainWindow
    from xhs_assistant.storage import Runtime
    from PySide6.QtGui import QFont, QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))
        ui.reload(keys[0]);settle(h);h.navigate('任务编排')
        c=ui.copy
        c.editors['title'].setPlainText('银色耳饰✨')
        c.editors['body'].setPlainText('今天戴银色耳饰。\n搭配白衬衫。')
        c.editors['topics'].setPlainText('耳饰, 白衬衫');assert c.flush()
        original=c.values();revision=c.current['revision']
        from xhs_assistant.codex_jobs import CodexJobs
        from xhs_assistant.codex_runtime import settings
        from test_codex_formal import result
        jobs=CodexJobs(h.service);batch=jobs.prepare(track,keys[0],settings(h.service));turn=jobs.start_round(batch['id'],'copy')
        jobs.finish_round(turn['id'],result(jobs,turn,title='金色耳饰✨',body='今天戴金色耳饰。\n很轻巧。\n搭配白衬衫。',topics='耳饰, 通勤'))
        ui.content_flow.refresh();p=ui.content_flow.panel
        p.history.setCurrentIndex(1)
        assert not c.dirty and c.current['revision']==revision and c.values()==original
        assert '标题 6/20' in p.candidate_heading.text()
        assert c.editors['title'].extraSelections()[0].cursor.selectedText()=='银'
        assert p.candidates['title'].extraSelections()[0].cursor.selectedText()=='金'
        assert c.editors['topics'].diff_topics == {'白衬衫'}
        assert p.candidates['topics'].diff_topics == {'通勤'}
        c.editors['topics'].resize(300,140);APP.processEvents()
        assert any('#ffd7d7' in b.styleSheet() for b in c.editors['topics'].buttons)
        w.resize(1440,980);w.show();APP.processEvents();w.grab().save(str(tmp_path/'diff.png'))
        c.editors['title'].setPlainText('金色耳饰✨')
        assert not c.editors['title'].extraSelections()
        p.candidates['title'].setPlainText('中'*21)
        assert '标题 21/20 · 超限，请修改' in p.candidate_heading.text()
        p.candidates['title'].setPlainText('金色耳饰✨')
        p.history.setCurrentIndex(0)
        assert not c.editors['body'].extraSelections() and not c.editors['topics'].diff_topics
        assert c.flush()
        saved=c.service.get(track,keys[0])['current']
        assert saved['body']==original['body'] and saved['topics']==original['topics']
    finally:w.close();h.close_service()


def test_review_terms_highlighted_in_amber_with_emoji_utf16_offsets():
    text = '✨20+💰，送运费险，支持七天无理由退货，几十元少量库存'
    spans = review_ranges(text)
    left = QPlainTextEdit(text); right = QPlainTextEdit(text)
    paint_pair(left, right)
    amber = [s.cursor.selectedText() for s in right.extraSelections()
             if s.format.background().color().name() == REVIEW]
    assert amber == ['20+💰', '运费险', '七天无理由退货', '几十元', '少量库存']
    assert len(spans) == len(amber)
    # Editing away the review term clears the amber highlight immediately.
    right.setPlainText('✨复古红金方糖耳钉，通勤百搭')
    paint_pair(left, right)
    assert not [s for s in right.extraSelections() if s.format.background().color().name() == REVIEW]
    left.close(); right.close()
