"""Selectable adopted-image cards backed by the real processing service."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QCheckBox,QPushButton,QScrollArea,QFrame,QSizePolicy
from .production_ui import ImagePreview

class CleanCards(QWidget):
    def __init__(self, flow):
        super().__init__();self.flow=flow;self.rows=[];self.key=None;self.signature=None;self.columns=0
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0)
        self.notice=QLabel();self.notice.setWordWrap(True);self.notice.setStyleSheet('background:#fff4dd; color:#784900; border:1px solid #d8a64b; border-radius:6px; padding:6px; font-weight:600;');self.notice.hide();box.addWidget(self.notice)
        bar=QHBoxLayout();box.addLayout(bar)
        self.count=QLabel();bar.addWidget(self.count,1)
        self.all=QPushButton('全选');self.none=QPushButton('清空选择')
        for b,value in ((self.all,True),(self.none,False)):
            bar.addWidget(b);b.clicked.connect(lambda _,v=value:self.select_all(v))
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QFrame.NoFrame);box.addWidget(self.scroll,1)
        self.canvas=QWidget();self.grid=QGridLayout(self.canvas);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(12);self.scroll.setWidget(self.canvas)
    def selected(self):return [r['slot']['id'] for r in self.rows if r['original'] is not None and r['check'].isChecked()]
    def changed(self):
        self.count.setText(f'已选择 {len(self.selected())} / {len(self.rows)} 张 · 默认全选已采用成品')
        self.flow.schedule_refresh()
    def select_all(self,value):
        for r in self.rows:
            if r['check'].isEnabled():r['check'].setChecked(value)
        self.changed()
    def refresh(self):
        ui=self.flow.ui;slots=ui.active_slots();key=ui.detail['draft']['id'] if ui.detail else None
        sig=(key,tuple((s['id'],s['adopted_version_id'],str(s['path'])) for s in slots))
        if sig!=self.signature:
            prior={r['slot']['id']:r['check'].isChecked() for r in self.rows if r['original'] is not None} if key==self.key else {}
            self.key=key;self.signature=sig
            while self.grid.count():
                item=self.grid.takeAt(0);item.widget().deleteLater()
            self.rows=[]
            for i,s in enumerate(slots):
                card=QFrame();card.setObjectName('flowCard');layout=QVBoxLayout(card)
                head=QHBoxLayout();layout.addLayout(head);head.addWidget(QLabel(f'图 {i+1}'+(' · 封面' if i==0 else '')),1)
                check=QCheckBox('选择');check.setEnabled(bool(s['adopted_version_id']));check.setChecked(prior.get(s['id'],True) if check.isEnabled() else False);head.addWidget(check)
                status=QLabel('未采用成品');layout.addWidget(status)
                picture=ImagePreview();picture.setMinimumHeight(240);picture.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding);picture.setStyleSheet('background:#f2f5f3; border-radius:6px;');layout.addWidget(picture,1)
                original=None;cleaned=False
                if s['adopted_version_id']:
                    try:
                        asset,version=ui.processing.service.original_input(s)
                        original=ui.host.service.paths([asset])[0]
                        cleaned=version!=s['adopted_version_id']
                        status.setText('本地处理完成' if cleaned else '此版本尚未去暗水印')
                        if version!=s['adopted_version_id']:picture.set_comparison(original,s['path'])
                        else:picture.display(s['path'])
                    except Exception as exc:status.setText(str(exc));check.setEnabled(False);check.setChecked(False)
                else:picture.display();picture.setText('先在图片制作中采用成品')
                actions=QHBoxLayout();layout.addLayout(actions)
                detection=QLabel();detection.setWordWrap(True);detection.setTextFormat(Qt.PlainText);layout.insertWidget(2,detection)
                verify=QPushButton('检测此图');actions.addWidget(verify)
                verify.clicked.connect(lambda _,n=i:self.verify(n))
                redo=QPushButton('单张重做');actions.addWidget(redo);redo.setEnabled(original is not None)
                history=QPushButton('版本');actions.addWidget(history);history.clicked.connect(lambda _,n=i:self.history(n))
                row={'slot':s,'check':check,'card':card,'picture':picture,'original':original,'redo':redo,'status':status,'cleaned':cleaned,'base_status':status.text(),'detection':detection}
                redo.clicked.connect(lambda _,n=i:self.redo(n));check.toggled.connect(self.changed);self.rows.append(row)
            self.columns=0;self.reflow();self.changed()
        if ui.detail:
            from .image_processing_ui import LABELS
            d=ui.detail['draft'];jobs=ui.processing.service.jobs(d['track_id'],d['id'])
            ui.processing.media.refresh_records()
            pending=[]
            for number,r in enumerate(self.rows,1):
                slot=r['slot'];r['status'].setText(r['base_status'])
                r['detection'].setText(ui.processing.media.text_for(slot))
                r['detection'].setToolTip(ui.processing.media.details_for(slot))
                needs_clean=r['original'] is not None and not r['cleaned']
                r['status'].setStyleSheet('color:#8a5100; font-weight:600;' if needs_clean else '')
                r['card'].setStyleSheet('QFrame#flowCard {border:2px solid #d8a64b; background:white; border-radius:10px;}' if needs_clean else '')
                if needs_clean:pending.append(str(number))
                job=next((j for j in jobs if j['slot_id']==slot['id'] and (j['input_version']==slot['adopted_version_id'] or j['output_version']==slot['adopted_version_id'])),None)
                if job and job['state']!='succeeded':
                    r['status'].setText(('此版本尚未去暗水印 · ' if needs_clean else '本地处理完成 · 重做')+LABELS[job['state']])
                    r['status'].setToolTip(job['message'])
            self.notice.setText('图 '+ '、'.join(pending)+'：当前版本尚未去暗水印。重新生成后需再次处理，请勾选并点击“处理选中图片”。' if pending else '')
            self.notice.setVisible(bool(pending))
        else:self.notice.hide()
        busy=ui.processing.running or ui.host.future is not None
        for r in self.rows:r['redo'].setEnabled(r['original'] is not None and not busy)
        self.setEnabled(not busy)
    def reflow(self):
        columns=min(max(len(self.rows),1),4 if self.width()>=1200 else 2 if self.width()>=650 else 1)
        if columns==self.columns:return
        self.columns=columns
        while self.grid.count():self.grid.takeAt(0)
        for i in range(self.grid.rowCount()):self.grid.setRowStretch(i,0)
        for i in range(self.grid.columnCount()):self.grid.setColumnStretch(i,0)
        for i,r in enumerate(self.rows):self.grid.addWidget(r['card'],i//columns,i%columns)
        for i in range(columns):self.grid.setColumnStretch(i,1)
        for i in range((len(self.rows)+columns-1)//columns):self.grid.setRowStretch(i,1)
    def resizeEvent(self,event):super().resizeEvent(event);self.reflow()
    def history(self,index):
        ui=self.flow.ui;ui.gallery.setCurrentRow(index);ui.processing.sync_selection();ui.version_dialog.exec()
    def redo(self,index):
        ui=self.flow.ui;ui.gallery.setCurrentRow(index);ui.processing.sync_selection();ui.processing.settings_dialog(redo=True)
    def verify(self,index):
        ui=self.flow.ui;ui.gallery.setCurrentRow(index)
        ui.processing.media.detect()
