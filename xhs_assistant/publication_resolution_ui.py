"""Explicit human reconciliation of uncertain local publication records."""
import json
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QLabel,QTableWidget,
    QTableWidgetItem,QHeaderView,QAbstractItemView,QComboBox,QLineEdit,QPlainTextEdit,
    QPushButton,QMessageBox,QDialogButtonBox)
from .publication import Publication


class ResolutionDialog(QDialog):
    def __init__(self,parent,library,track):
        super().__init__(parent);self.service=Publication(library);self.track=track;self.records=[]
        self.setWindowTitle('待核实发布记录');self.resize(920,680)
        layout=QVBoxLayout(self)
        hint=QLabel('请先自行核实平台记录，再登记结论。确认未发布不会自动重发；无法确定时关闭并保留待核实。')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(['任务标题','商品','记录时间','记录编号'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setWordWrap(False);self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        layout.addWidget(self.table,1)
        self.details=QPlainTextEdit();self.details.setReadOnly(True);self.details.setMaximumHeight(150);layout.addWidget(self.details)
        form=QFormLayout();layout.addLayout(form)
        self.decision=QComboBox();self.decision.addItem('请选择核实结果',None)
        self.decision.addItem('确认已发布','succeeded');self.decision.addItem('确认未发布','failed')
        form.addRow('核实结果',self.decision)
        self.note=QLineEdit();self.note.setPlaceholderText('确认已发布时必填');form.addRow('平台笔记 ID',self.note)
        self.basis=QPlainTextEdit();self.basis.setMaximumHeight(90);form.addRow('核实依据（必填）',self.basis)
        self.message=QLabel();self.message.setWordWrap(True);layout.addWidget(self.message)
        self.save=QPushButton('保存人工核实结果');self.save.clicked.connect(self.submit);layout.addWidget(self.save)
        box=QDialogButtonBox(QDialogButtonBox.Close);box.button(QDialogButtonBox.Close).setText('关闭');box.rejected.connect(self.reject);layout.addWidget(box)
        self.table.itemSelectionChanged.connect(self.select);self.refresh()

    def refresh(self):
        self.records=self.service.pending(self.track);self.table.setRowCount(0)
        for r in self.records:
            row=self.table.rowCount();self.table.insertRow(row)
            for col,text in enumerate([r['title'] or '无标题',r['product_name'],r['created'],r['id']]):
                item=QTableWidgetItem(text);item.setToolTip(text);self.table.setItem(row,col,item)
        self.save.setEnabled(False);self.details.clear()
        self.message.setText('暂无待核实记录。' if not self.records else f'共 {len(self.records)} 条，请选中一条核实。')

    def select(self):
        row=self.table.currentRow();self.save.setEnabled(0<=row<len(self.records))
        self.decision.setCurrentIndex(0);self.note.clear();self.basis.clear()
        if not 0<=row<len(self.records):return
        r=self.records[row];evidence=json.loads(r['evidence'])
        snapshot=json.loads(r['attempt_snapshot']) if r['attempt_snapshot'] else {}
        account=snapshot.get('account',{})
        self.details.setPlainText(('【本地模拟记录】\n' if evidence.get('simulation') else '')+
            '任务：'+r['draft_id']+'\n账号：'+str(account.get('account_name','未记录'))+
            '\n原始记录：\n'+json.dumps(evidence,ensure_ascii=False,indent=2))

    def submit(self):
        row=self.table.currentRow()
        if not 0<=row<len(self.records):return
        decision=self.decision.currentData();basis=self.basis.toPlainText().strip();note=self.note.text().strip()
        if not decision or not basis or (decision=='succeeded' and not note):
            self.message.setText('请选择结果、填写核实依据；确认已发布还需填写笔记 ID。');return
        prompt=QMessageBox(self);prompt.setWindowTitle('保存核实结论');prompt.setTextFormat(Qt.PlainText)
        prompt.setText('将此记录标记为'+('已发布，并从本次清单移除。' if decision=='succeeded' else '确认未发布，解除此记录的待核实限制；不会自动重发。')+'\n\n核实依据：'+basis)
        yes=prompt.addButton('保存结论',QMessageBox.AcceptRole);cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel);prompt.exec()
        if prompt.clickedButton()!=yes:return
        record=self.records[row]
        try:
            self.service.resolve(self.track,record['id'],record['evidence'],decision,basis,note);self.refresh()
            self.message.setText('核实结论已保存，原始记录已保留。')
        except Exception as exc:self.message.setText(str(exc))
