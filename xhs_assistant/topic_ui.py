"""Topic chips shared by editable drafts, read-only candidates and previews."""
import random
from PySide6.QtCore import Qt, Signal, QTimer, QStringListModel
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QPushButton,
    QLineEdit,QLabel,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
    QInputDialog,QMessageBox,QCompleter,QSpinBox,QComboBox,QDialog,QDialogButtonBox)
from .topics import Topics, parse_topics


class TopicCount(QSpinBox):
    def __init__(self):
        super().__init__(); self.setRange(1,100); self.setValue(5)
        self.setAccessibleName('随机话题数量')
    def wheelEvent(self, event): event.ignore()


class TopicRange(QWidget):
    valueChanged=Signal()
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(36)
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0)
        row=QHBoxLayout();layout.addLayout(row)
        self.minimum=TopicCount();self.maximum=TopicCount()
        self.minimum.setMinimumHeight(32);self.maximum.setMinimumHeight(32)
        self.minimum.setAccessibleName('最少话题数量');self.maximum.setAccessibleName('最多话题数量')
        for label,control in [('最少',self.minimum),('最多',self.maximum)]:
            group=QHBoxLayout();group.setSpacing(6)
            text=QLabel(label);text.setBuddy(control);group.addWidget(text);group.addWidget(control)
            row.addLayout(group)
            control.valueChanged.connect(lambda _:self.valueChanged.emit())
        row.setSpacing(20);row.addStretch()
        self.setValue((3,5))
        self.error=QLabel();self.error.setWordWrap(True);self.error.hide();layout.addWidget(self.error)
        self.valueChanged.connect(self.validate)
        self.setToolTip('每篇在上下限内独立抽取数量；两值相同为固定数量。')
    def setValue(self,value):
        low,high=Topics.bounds(value)
        self.minimum.setValue(low);self.maximum.setValue(high)
    def value(self):
        return self.minimum.value(),self.maximum.value()
    def validate(self):
        try:Topics.bounds(self.value());self.error.setText('')
        except ValueError as exc:self.error.setText(str(exc))
        self.error.setVisible(bool(self.error.text()))


class TopicEditor(QWidget):
    textChanged = Signal()
    def __init__(self, parent=None, inline_add=False, allow_add=True):
        super().__init__(parent)
        self.allow_add=allow_add;self.inline_add=inline_add and allow_add;self.suggestions=[]
        self.names=[]; self.value=''; self.readonly=False; self.expanded=False; self.placeholder='暂无话题'
        self.diff_topics = set(); self.diff_color = ''
        layout=QVBoxLayout(self); layout.setContentsMargins(4,4,4,4); layout.setSpacing(4)
        self.chips=QWidget(); self.buttons=[];layout.addWidget(self.chips)
        self.plus_button = QPushButton('＋', self.chips)
        self.plus_button.setAccessibleName('随机添加一个话题')
        self.plus_button.setToolTip('从话题库随机添加一个话题')
        self.plus_button.setCursor(Qt.PointingHandCursor)
        self.plus_button.clicked.connect(self.add_one)
        self.hint=QLabel(self.placeholder); layout.addWidget(self.hint)
        self.more=QPushButton('展开全部'); self.more.clicked.connect(self.toggle); layout.addWidget(self.more,0,Qt.AlignLeft)
        row=QHBoxLayout(); layout.addLayout(row)
        self.input=QLineEdit(); self.input.setPlaceholderText('输入或粘贴话题，逗号分隔，回车添加')
        self.input.setAccessibleName('添加话题'); self.input.returnPressed.connect(self.add_input); row.addWidget(self.input,1)
        self.add_button=QPushButton('添加'); self.add_button.clicked.connect(self.add_input); row.addWidget(self.add_button)
        if inline_add or not allow_add:self.input.hide();self.add_button.hide()
        self.suggestion_model=QStringListModel(self)
        self.completer=QCompleter(self.suggestion_model,self.input)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        if self.allow_add:self.input.setCompleter(self.completer)
        self.rebuild()

    def set_suggestions(self, names):
        suggestions = list(names)
        if suggestions != self.suggestions:
            self.suggestions = suggestions
            self.suggestion_model.setStringList(suggestions)

    def toPlainText(self): return self.value
    def set_diff_topics(self, names, color):
        if self.diff_topics == names and self.diff_color == color: return
        self.diff_topics = set(names); self.diff_color = color; self.rebuild()
    def setPlainText(self, text):
        names=parse_topics(text)
        if text==self.value: return
        self.value=text; self.names=names; self.rebuild(); self.textChanged.emit()
    def clear(self): self.setPlainText('')
    def isReadOnly(self): return self.readonly
    def setReadOnly(self, value):
        if self.readonly == value:
            return
        self.readonly=value; self.input.setVisible(not value and not self.inline_add and self.allow_add); self.add_button.setVisible(not value and not self.inline_add and self.allow_add); self.rebuild()
    def setPlaceholderText(self,text): self.placeholder=text; self.hint.setText(text)
    def setTabChangesFocus(self,value): pass
    def add_input(self):
        if self.readonly or not self.allow_add: return
        self.setPlainText(', '.join(dict.fromkeys(self.names+parse_topics(self.input.text())))); self.input.clear()
    def add_one(self):
        if self.readonly or not self.allow_add: return
        existing = set(self.names)
        pool = [name for name in dict.fromkeys(self.suggestions) if name and name not in existing]
        if not pool:
            QMessageBox.information(self, '添加话题', '当前赛道话题库已无未添加的可用话题。')
            return
        self.setPlainText(', '.join(self.names + [random.choice(pool)]))
    def remove(self,name):
        if not self.readonly: self.setPlainText(', '.join(n for n in self.names if n!=name))
    def toggle(self): self.expanded=not self.expanded; self.rebuild()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.rebuild()
    def rebuild(self):
        for widget in self.buttons:widget.hide();widget.deleteLater()
        self.buttons=[]
        width=max(140,self.width()-12); used=0; row=0; column=0; hidden=0
        for name in self.names:
            w=min(width,self.fontMetrics().horizontalAdvance(name)+42)
            if used and used+w>width: row+=1; column=0; used=0
            if row>=2 and not self.expanded: hidden+=1; continue
            label=self.fontMetrics().elidedText(name,Qt.ElideRight,max(50,w-36))
            chip=QPushButton(label+(' ×' if not self.readonly else ''),self.chips)
            chip.setToolTip(name); chip.setAccessibleName(('移除话题 ' if not self.readonly else '话题 ')+name)
            chip.setStyleSheet('QPushButton {background:#eaf1fd;color:#245dc1;border:1px solid #ceddf5;border-radius:12px;padding:4px 8px;}')
            if name in self.diff_topics:
                chip.setStyleSheet('QPushButton {background:'+self.diff_color+';color:#253332;border:1px solid #b8c4bb;border-radius:12px;padding:4px 8px;}')
                chip.setToolTip(name+' · 对比中新增或移除的话题')
            chip.setFixedWidth(w)
            if self.readonly: chip.setFocusPolicy(Qt.NoFocus)
            else: chip.clicked.connect(lambda checked=False,n=name:self.remove(n))
            chip.setGeometry(used,row*34,w,30);chip.show();self.buttons.append(chip);used+=w+5;column+=1
        show_plus = self.inline_add and not self.readonly
        if show_plus:
            row=min(row,1) if not self.expanded else row
            if hidden:row=2;used=0
            elif used+52>width:row+=1;used=0
            self.plus_button.setGeometry(used,row*34,48,30)
        self.plus_button.setVisible(show_plus)
        self.chips.setFixedHeight((min(row+1,3 if self.inline_add else 2) if not self.expanded else row+1)*34 if self.names or show_plus else 0)
        self.hint.setVisible(not self.names)
        self.more.setVisible(bool(hidden) or self.expanded)
        self.more.setText(f'展开全部（另 {hidden} 个）' if not self.expanded else '收起')
        # Chip rows change after resize/diff updates; reserve their actual height
        # before the surrounding production grid distributes its remaining space.
        self.layout().invalidate();self.setMinimumHeight(self.layout().minimumSize().height());self.updateGeometry()


class TopicLibrary(QWidget):
    def __init__(self,host):
        super().__init__(); self.host=host; layout=QVBoxLayout(self)
        top=QHBoxLayout(); layout.addLayout(top)
        self.search=QLineEdit(); self.search.setPlaceholderText('搜索话题'); top.addWidget(self.search,1)
        for text,action in [('添加 / 批量粘贴',self.add),('编辑话题',self.edit),('启用',lambda:self.enable(True)),('停用',lambda:self.enable(False)),('查看来源',self.sources)]:
            b=QPushButton(text); b.clicked.connect(action); top.addWidget(b)
        self.status_filter=QComboBox();self.status_filter.addItems(['启用','停用','无有效来源','全部'])
        self.status_filter.setAccessibleName('按话题状态筛选');top.insertWidget(1,self.status_filter)
        self.status_filter.currentTextChanged.connect(self.refresh)
        self.count=QLabel(); layout.addWidget(self.count)
        self.table=QTableWidget(0,4); self.table.setHorizontalHeaderLabels(['话题','来源笔记数','添加方式','状态'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.verticalHeader().hide(); layout.addWidget(self.table,1)
        hint=QLabel('仅汇总笔记的标签字段；统一改名会同步关联笔记。停用只影响随机，正文和已有任务保持原样。')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.search.textChanged.connect(self.refresh)
        self.table.itemDoubleClicked.connect(self.edit)
    def service(self): return Topics(self.host.service)
    def refresh(self,*args):
        self.table.setRowCount(0); track=self.host.current_track()
        records=self.service().list(track) if track else []
        query=self.search.text().strip()
        for r in records:
            if query and query not in r['name']:continue
            state='启用' if r['enabled'] and (r['manual'] or r['source_count']) else ('无有效来源' if r['enabled'] else '停用')
            if self.status_filter.currentText() not in ('全部',state):continue
            row=self.table.rowCount(); self.table.insertRow(row)
            for col,text in enumerate([r['name'],str(r['source_count']),'手动添加' if r['manual'] else '笔记提取',state]):
                item=QTableWidgetItem(text); item.setData(Qt.UserRole,r['id']); self.table.setItem(row,col,item)
        self.count.setText(f'当前赛道共 {len(records)} 个话题 · 匹配 {self.table.rowCount()} 个')
    def add(self):
        track=self.host.current_track()
        if not track:return
        text,ok=QInputDialog.getMultiLineText(self,'添加话题','支持逗号或换行分隔多个话题')
        if ok and text.strip():
            try:self.service().add(track,text); self.refresh()
            except Exception as e:QMessageBox.warning(self,'未添加',str(e))
    def enable(self,enabled):
        try:
            for row in {i.row() for i in self.table.selectedIndexes()}:
                self.service().set_enabled(self.host.current_track(),self.table.item(row,0).data(Qt.UserRole),enabled)
            self.refresh()
        except Exception as e:QMessageBox.warning(self,'未更改',str(e))
    def edit(self,*args):
        row=self.table.currentRow()
        if row<0:return
        key=self.table.item(row,0).data(Qt.UserRole);track=self.host.current_track()
        dialog=QDialog(self);dialog.setWindowTitle('编辑话题');dialog.resize(540,300)
        layout=QVBoxLayout(dialog);layout.addWidget(QLabel('话题名称'))
        field=QLineEdit(self.table.item(row,0).text());field.setAccessibleName('话题名称');layout.addWidget(field)
        hint=QLabel('统一修改当前赛道关联笔记的标签，保留历史版本；正文和已有任务保持原样。');hint.setWordWrap(True);layout.addWidget(hint)
        impact=QLabel();impact.setWordWrap(True);impact.setTextFormat(Qt.PlainText);layout.addWidget(impact)
        error=QLabel();error.setWordWrap(True);error.setTextFormat(Qt.PlainText);layout.addWidget(error)
        box=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);layout.addWidget(box)
        box.button(QDialogButtonBox.Save).setText('保存');box.button(QDialogButtonBox.Cancel).setText('取消')
        preview=None
        def update_preview():
            nonlocal preview
            try:
                preview=self.service().rename_preview(track,key,field.text())
                count=len(preview['versions'])
                impact.setText(f'将同步修改 {count} 篇笔记。'+
                    (f'将合并到已有话题“{preview["name"]}”，保留目标的'+('启用' if preview['target']['enabled'] else '停用')+'状态。' if preview['target'] else '')+
                    '\n以后导入旧名称会自动使用新名称。')
                box.button(QDialogButtonBox.Save).setEnabled(True);error.clear()
            except Exception as exc:
                preview=None;impact.clear();error.setText(str(exc));box.button(QDialogButtonBox.Save).setEnabled(False)
        def save():
            if preview is None:return
            try:self.service().rename(track,key,field.text(),expected=preview)
            except Exception as exc:
                update_preview();error.setText(str(exc)+' 已更新影响范围，请核对后再次保存。');return
            dialog.accept()
        field.textChanged.connect(update_preview);update_preview()
        box.accepted.connect(save);box.rejected.connect(dialog.reject)
        if dialog.exec()==QDialog.Accepted:
            self.refresh()
            current=self.host.note_list.currentItem()
            key=current.data(Qt.UserRole)['id'] if current else None
            self.host.reload_edited_note(key)
    def sources(self):
        row=self.table.currentRow()
        if row<0:return
        records=self.service().sources(self.host.current_track(),self.table.item(row,0).data(Qt.UserRole))
        TopicSourcesDialog(self,self.table.item(row,0).text(),records).exec()


class TopicSourcesDialog(QDialog):
    def __init__(self,parent,name,records):
        super().__init__(parent);self.setWindowTitle('话题来源');self.resize(820,500)
        layout=QVBoxLayout(self);label=QLabel('话题：'+name);label.setTextFormat(Qt.PlainText);layout.addWidget(label)
        search=QLineEdit();search.setPlaceholderText('筛选笔记标题或 ID');layout.addWidget(search)
        self.table=QTableWidget(0,2);self.table.setHorizontalHeaderLabels(['笔记标题','笔记 ID'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(False);self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents)
        layout.addWidget(self.table,1);self.count=QLabel();layout.addWidget(self.count)
        def render(text=''):
            self.table.setRowCount(0)
            for record in sorted(records,key=lambda r:(r['title'],r['external_id'])):
                if text.casefold() not in (record['title']+' '+record['external_id']).casefold():continue
                row=self.table.rowCount();self.table.insertRow(row)
                for col,value in enumerate([record['title'] or '无标题',record['external_id']]):
                    item=QTableWidgetItem(value);item.setToolTip(value);self.table.setItem(row,col,item)
            self.count.setText(f'共 {len(records)} 篇来源笔记 · 当前显示 {self.table.rowCount()} 篇' if records else '没有当前笔记来源；手动话题可以独立使用。')
        search.textChanged.connect(render);render()
        box=QDialogButtonBox(QDialogButtonBox.Close);box.button(QDialogButtonBox.Close).setText('关闭');box.rejected.connect(self.reject);layout.addWidget(box)
