from PySide6.QtWidgets import QApplication
from xhs_assistant.status_hint import StatusHint

APP=QApplication.instance() or QApplication([])


def test_success_collapses_but_new_error_cancels_expiry():
    hint=StatusHint()
    assert hint.isHidden()
    hint.success('已保存')
    assert hint.expiry.isActive() and not hint.isHidden()
    hint.setText('保存失败，请重试')
    assert not hint.expiry.isActive() and hint.text()=='保存失败，请重试'
    hint.success('已完成')
    hint.expiry.timeout.emit()
    assert hint.isHidden() and hint.text()=='' and not hint.expiry.isActive()
