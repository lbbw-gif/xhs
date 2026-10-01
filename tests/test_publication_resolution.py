import json
import pytest
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library,encode,now
from xhs_assistant.production import Production
from xhs_assistant.publication import Publication


@pytest.fixture
def pending(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime);track=lib.save_track('测试')
    product=lib.save_product(track,'product')
    key=Production(lib).create_plan(Production(lib).preview(track,product,'spread',1,1))[0]
    evidence=encode({'phase':'receipt','simulation':True,'message':'超时'})
    lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',('record',key,'uncertain',evidence,now()))).result()
    lib.db.submit(lambda c:c.execute('INSERT INTO publication_queue VALUES (?,?)',(key,now()))).result()
    yield lib,track,key,evidence
    runtime.close()


def test_resolve_success_preserves_evidence_and_removes_queue(pending):
    lib,track,key,evidence=pending;service=Publication(lib)
    assert len(service.pending(track))==1
    service.resolve(track,'record',evidence,'succeeded','人工查到笔记','note-id')
    record=lib.query('SELECT * FROM publication_records')[0]
    assert record['state']=='succeeded'
    saved=json.loads(record['evidence']);assert saved['previous']==json.loads(evidence)
    assert saved['note_id']=='note-id' and saved['simulation']
    assert not service.pending(track) and not lib.query('SELECT * FROM publication_queue')
    with pytest.raises(ValueError,match='变化'):service.resolve(track,'record',evidence,'failed','重复核实')


def test_resolve_failure_requires_basis_and_track(pending):
    lib,track,key,evidence=pending;service=Publication(lib)
    with pytest.raises(ValueError):service.resolve(track,'record',evidence,'failed','')
    with pytest.raises(ValueError):service.resolve(track,'record',evidence,'succeeded','依据')
    other=lib.save_track('其他')
    with pytest.raises(ValueError):service.resolve(other,'record',evidence,'failed','依据')
    service.resolve(track,'record',evidence,'failed','在平台核实确实未发布')
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='failed'
    assert lib.query('SELECT * FROM publication_queue')


def test_active_attempt_or_changed_evidence_blocks_resolution(pending):
    lib,track,key,evidence=pending;service=Publication(lib)
    with pytest.raises(ValueError,match='变化'):service.resolve(track,'record','{}','failed','依据')
    lib.db.submit(lambda c:c.execute('INSERT INTO browser_fill_attempts VALUES (?,?,?,?,?,?,?,?,?)',
        ('attempt',key,'{}','running','test','','{}',now(),now()))).result()
    with pytest.raises(ValueError,match='运行'):service.resolve(track,'record',evidence,'failed','依据')
    assert lib.query('SELECT evidence FROM publication_records')[0]['evidence']==evidence


def test_resolution_dialog_cancel_then_save(pending,monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication,QMessageBox
    from xhs_assistant.publication_resolution_ui import ResolutionDialog
    app=QApplication.instance() or QApplication([])
    lib,track,key,evidence=pending;dialog=ResolutionDialog(None,lib,track)
    dialog.table.selectRow(0);dialog.decision.setCurrentIndex(1);dialog.basis.setPlainText('核实依据');dialog.note.setText('note')
    accept=False
    def confirm(box):
        assert box.defaultButton().text()=='取消'
        next(b for b in box.buttons() if b.text()==('保存结论' if accept else '取消')).click()
    monkeypatch.setattr(QMessageBox,'exec',confirm)
    dialog.submit();assert Publication(lib).pending(track)
    accept=True;dialog.submit();assert not Publication(lib).pending(track)
