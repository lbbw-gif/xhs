"""Target-bound thumbnail actions shared by production and final preview."""
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QMenu


class ImageContextMenu(QObject):
    def __init__(self, gallery, context, editable, execute, notify):
        super().__init__(gallery)
        self.gallery=gallery;self.context=context;self.editable=editable
        self.execute=execute;self.notify=notify
        gallery.installEventFilter(self);gallery.viewport().installEventFilter(self)

    def build_menu(self, row):
        gallery=self.gallery
        if not 0<=row<gallery.count():return None
        gallery.setCurrentRow(row)
        context=self.context()
        if context is None:return None
        menu=QMenu(gallery)
        for label,action,permitted in (
                ('前移','previous',row>0),('后移','next',row<gallery.count()-1),
                ('设为首图','cover',row>0),('删除图片','delete',True)):
            if action=='delete':menu.addSeparator()
            item=menu.addAction(label);item.setData(action)
            item.setEnabled(bool(permitted and self.editable()))
            item.triggered.connect(lambda checked=False,a=action,c=context:self.invoke(c,a))
        return menu

    def invoke(self, captured, action):
        if captured!=self.context():
            self.notify('图片或任务已变化，请重新右键选择图片。');return
        if not self.editable():return
        self.execute(action)

    def eventFilter(self, watched, event):
        keyboard=(event.type()==QEvent.KeyPress and
                  (event.key()==Qt.Key_Menu or (event.key()==Qt.Key_F10 and event.modifiers() & Qt.ShiftModifier)))
        if event.type()!=QEvent.ContextMenu and not keyboard:return False
        gallery=self.gallery
        if not gallery.isEnabled():return True
        if keyboard or event.reason()==QContextMenuEvent.Keyboard:
            row=gallery.currentRow()
            position=gallery.viewport().mapToGlobal(gallery.visualItemRect(gallery.currentItem()).center()) if row>=0 else gallery.mapToGlobal(gallery.rect().center())
        else:
            position=event.globalPos();item=gallery.itemAt(gallery.viewport().mapFromGlobal(position))
            row=gallery.row(item) if item else -1
        menu=self.build_menu(row)
        if menu:
            if hasattr(gallery,'_reset_press'):gallery._reset_press()
            self.open_menu=menu
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(position)
        event.accept();return True


def production_context(ui, gallery, slots):
    if not ui.detail or not 0<=gallery.currentRow()<len(slots):return None
    draft=ui.detail['draft']
    return (draft['track_id'],draft['id'],draft['revision'],
            tuple((s['id'],s.get('adopted_version_id')) for s in slots),slots[gallery.currentRow()]['id'])


def editable(ui):
    return bool(ui.detail) and ui.host.future is None and not ui.processing.running and not ui.copy.fill_locked
