"""Native production views. Widgets delegate every mutation to the existing controllers."""
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,
    QPushButton,QComboBox,QPlainTextEdit,QLineEdit,QCheckBox,QScrollArea,QFrame,
    QSplitter,QStackedWidget,QMenu,QSizePolicy)
from .copywriting import FIELDS,LABELS
from .topic_ui import TopicEditor


STYLE='''
QWidget#contentWorkspace {background:white;color:#222;}
QWidget#contentWorkspace QWidget {background:white;color:#222;}
QWidget#contentWorkspace QLabel {color:#333;background:transparent;}
QWidget#contentWorkspace QFrame#flowCard,QWidget#contentWorkspace QFrame#workspaceCard {background:white;border:1px solid #ddd;border-radius:6px;}
QWidget#contentWorkspace QPushButton {background:white;color:#222;border:1px solid #bbb;border-radius:5px;padding:7px 12px;min-height:18px;}
QWidget#contentWorkspace QPushButton:hover {background:#f3f3f3;border-color:#555;}
QWidget#contentWorkspace QPushButton:focus {border:2px solid #333;}
QWidget#contentWorkspace QPushButton:disabled {color:#888;border-color:#ddd;background:#fafafa;}
QWidget#contentWorkspace QPushButton[primary="true"] {background:#222;color:white;border-color:#222;font-weight:600;}
QWidget#contentWorkspace QPushButton[primary="true"]:disabled {background:#eee;color:#888;border-color:#ddd;}
QWidget#contentWorkspace QPushButton[link="true"] {border:0;background:transparent;padding:5px 8px;}
QWidget#contentWorkspace QPushButton[link="true"]:focus {border:1px solid #333;}
QWidget#contentWorkspace QPushButton[tab="true"] {border:0;border-bottom:2px solid transparent;border-radius:0;}
QWidget#contentWorkspace QPushButton[tab="true"]:checked {border-bottom-color:#222;font-weight:600;}
QWidget#contentWorkspace QPushButton#flowStep {background:white;border:0;border-bottom:2px solid transparent;text-align:left;border-radius:0;}
QWidget#contentWorkspace QPushButton#flowStep:checked {border-bottom-color:#222;font-weight:600;}
QWidget#contentWorkspace QPlainTextEdit,QWidget#contentWorkspace QLineEdit {background:white;color:#222;border:1px solid #ddd;border-radius:5px;padding:9px;selection-background-color:#ddd;selection-color:#111;}
QWidget#contentWorkspace QPlainTextEdit:focus,QWidget#contentWorkspace QLineEdit:focus {border:1px solid #444;}
QWidget#contentWorkspace QComboBox {background:white;color:#222;border:1px solid #ccc;border-radius:4px;padding:5px;}
QWidget#contentWorkspace QListWidget {background:white;color:#222;border:0;}
QWidget#contentWorkspace QListWidget::item:selected {background:#eee;color:#111;border:1px solid #555;border-radius:4px;}
QWidget#contentWorkspace QScrollArea {background:white;border:0;}
QWidget#contentWorkspace QScrollBar {background:#fafafa;}
QWidget#contentWorkspace QProgressBar {border:1px solid #ddd;background:#fafafa;color:#222;}
QWidget#contentWorkspace QProgressBar::chunk {background:#555;}
QWidget#contentWorkspace QCheckBox {color:#333;}
'''


def label(value=''):
    w=QLabel(value);w.setTextFormat(Qt.PlainText);w.setWordWrap(True);return w


def button(caption,callback,layout,link=False):
    w=QPushButton(caption);w.setProperty('link',link);w.clicked.connect(callback);layout.addWidget(w);return w


def scroll(widget):
    area=QScrollArea();area.setWidgetResizable(True);area.setFrameShape(QFrame.NoFrame);area.setWidget(widget);return area


def build_panel(p):
    """Reuse the live copy editor instances and retain controller-facing widget names."""
    root=QVBoxLayout(p);root.setContentsMargins(12,8,12,8);root.setSpacing(10)
    tools=QHBoxLayout();root.addLayout(tools)
    p.tasks_button=button('任务',p.toggle_tasks,tools,True)
    p.product_label=label('选择笔记开始');p.product_label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);tools.addWidget(p.product_label,1)
    p.save_label=label();tools.addWidget(p.save_label)
    p.ui.copy.save_status.textChanged.connect(lambda _:refresh_save_status(p))
    p.ui.saved.textChanged.connect(lambda _:refresh_save_status(p))
    p.references=button('参考与要求',p.edit_references,tools,True)
    p.settings_button=button('Codex 设置',p.configure,tools,True)
    p.more=button('更多',lambda:None,tools,True);menu=QMenu(p.more);p.more.setMenu(menu)
    for caption,callback in [('重新生成文案',p.generate_copy),('原文字 API 改写',p.api_copy),
        ('直接使用当前文案（跳过 AI）',p.confirm_current_copy),('旧图片任务包与采用',p.legacy_images),
        ('重新准备 Codex 任务包',p.new_batch),('文案编辑与恢复历史',p.flow.copy_history)]:menu.addAction(caption,callback)
    p.resample_menu=menu.addMenu('换素材（先预览再采用）')
    from .material_sampling import LABELS as SAMPLING
    for kind,caption in SAMPLING.items():p.resample_menu.addAction(caption,lambda _,k=kind:p.ui.resample(k))
    tabs=QHBoxLayout();root.addLayout(tabs)
    p.view_buttons=[]
    for index,caption in enumerate(('文案','图片')):
        b=button(caption,lambda _,i=index:p.set_view(i),tabs);b.setCheckable(True);b.setProperty('tab',True);p.view_buttons.append(b)
    tabs.addStretch();p.note_title=label();p.note_title.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);tabs.addWidget(p.note_title,1)
    p.pages=QStackedWidget();root.addWidget(p.pages,1)
    copy=QWidget();box=QVBoxLayout(copy);box.setContentsMargins(4,0,4,4);box.setSpacing(10)
    row=QHBoxLayout();box.addLayout(row)
    p.current_heading=label('原文 / 当前文案');row.addWidget(p.current_heading,1)
    p.history=QComboBox();p.history.setAccessibleName('文案候选版本');p.history.setMaximumWidth(260);p.history.currentIndexChanged.connect(p.choose_copy);row.addWidget(p.history)
    p.compare_toggle=button('对照原稿',p.paint,row);p.compare_toggle.setCheckable(True)
    p.copy_feedback_toggle=button('修改文案',lambda:None,row);p.copy_feedback_toggle.setCheckable(True)
    p.copy_versions_button=button('文案历史',p.flow.copy_history,row,True)
    p.copy_feedback_panel=QWidget();feedback=QVBoxLayout(p.copy_feedback_panel);feedback.setContentsMargins(10,4,10,6)
    feedback.addWidget(label('修改意见'))
    p.feedback=QLineEdit();p.feedback.setAccessibleName('文案修改意见');p.feedback.setPlaceholderText('例如：保留开头，更口语一些');feedback.addWidget(p.feedback)
    scope=QHBoxLayout();feedback.addLayout(scope);scope.addWidget(label('重写范围'));p.scopes={}
    for field in FIELDS:
        c=QCheckBox(LABELS[field]);c.setChecked(True);c.toggled.connect(lambda value,f=field:p.ui.copy.fields[f].setChecked(value));p.scopes[field]=c;scope.addWidget(c)
    scope.addStretch();p.rewrite=button('按意见重写',p.rewrite_copy,scope)
    box.addWidget(p.copy_feedback_panel);p.copy_feedback_panel.hide();p.copy_feedback_toggle.toggled.connect(p.toggle_copy_feedback)
    p.splitter=QSplitter(Qt.Horizontal);p.splitter.setChildrenCollapsible(False)
    canvas=QWidget();grid=QGridLayout(canvas);p.copy_grid=grid;grid.setContentsMargins(0,0,0,0);grid.setHorizontalSpacing(16)
    p.candidate_heading=label('候选 · 可编辑');grid.addWidget(p.candidate_heading,0,1)
    p.candidates={}
    for row,field in enumerate(FIELDS):
        grid.addWidget(label(LABELS[field]),row*2+1,0,1,2)
        current=p.ui.copy.editors[field]
        if field=='topics':
            current.allow_add=True;current.inline_add=True;current.setReadOnly(current.isReadOnly());candidate=TopicEditor(allow_add=True,inline_add=True)
            for editor in (current,candidate):editor.monochrome=True;editor.rebuild()
        else:
            candidate=QPlainTextEdit();candidate.setTabChangesFocus(True)
            for editor in (current,candidate):
                if field=='title':editor.setFixedHeight(60);editor.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff);editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                else:editor.setMinimumHeight(180)
        grid.addWidget(current,row*2+2,0);grid.addWidget(candidate,row*2+2,1)
        candidate.textChanged.connect(p.candidate_changed);current.textChanged.connect(p.paint_later);current.textChanged.connect(p.current_changed);p.candidates[field]=candidate
    grid.setColumnStretch(0,1);grid.setColumnStretch(1,1);grid.setRowStretch(4,1)
    p.splitter.addWidget(canvas);box.addWidget(p.splitter,1)
    p.stage_scroll=scroll(copy);p.pages.addWidget(p.stage_scroll)
    p.stage_scroll.setMinimumWidth(0)
    hint=QHBoxLayout();box.addLayout(hint);hint.addWidget(p.ui.copy.title_count);hint.addStretch()
    p.image_scroll=scroll(build_images(p));p.pages.addWidget(p.image_scroll)
    # A single dock owns the actual action widgets: only one is shown for a state.
    p.generate=QPushButton('生成文案候选');p.generate.clicked.connect(p.generate_copy)
    p.confirm_generate=QPushButton('确认文案并生成图片');p.confirm_generate.clicked.connect(p.generate_images)
    p.adopt_images_button=QPushButton('确认全部图片');p.adopt_images_button.clicked.connect(p.adopt_images)
    p.status_label=p.flow.message
    p.stop_button=QPushButton('停止');p.stop_button.clicked.connect(p.stop)
    p.view_buttons[0].setChecked(True)
    p.ui.image_file_tools.hide();p.ui.image_order_tools.hide()
    p.image_feedback.textEdited.connect(lambda _:p.save_image_feedback() if p.batch else None)


def build_images(p):
    from .production_ui import ImagePreview
    from .content_filmstrip import Filmstrip
    from .image_context_menu import ImageContextMenu,production_context
    panel=QWidget();box=QVBoxLayout(panel);box.setContentsMargins(4,0,4,4)
    tools=QHBoxLayout();box.addLayout(tools)
    p.image_heading=label('图片');tools.addWidget(p.image_heading,1)
    p.image_feedback_toggle=button('修改图片',lambda:None,tools,True);p.image_feedback_toggle.setCheckable(True);p.image_feedback_toggle.setChecked(True)
    p.image_feedback_toggle.toggled.connect(p.toggle_image_feedback)
    p.image_more=button('图片工具',lambda:None,tools);menu=QMenu(p.image_more);p.image_more.setMenu(menu)
    for caption,callback in [('放大对比',p.enlarge),('仅换图片（保留文案）',lambda:p.media_action('random')),
        ('导入成品',p.ui.import_images),('替换单张',p.ui.replace_one),('恢复移除图片',lambda:p.ui.restore_dialog.exec()),
        ('已采用版本与处理历史',lambda:p.ui.version_dialog.exec())]:menu.addAction(caption,callback)
    p.random_images=QPushButton('仅换图片');p.random_images.clicked.connect(lambda:p.media_action('random'));p.random_images.hide()
    p.image_quality=label();p.image_quality.hide();box.addWidget(p.image_quality)
    p.image_error=label();p.image_error.setStyleSheet('color:#b42318;border-left:3px solid #b42318;padding:6px;');p.image_error.hide();box.addWidget(p.image_error)
    p.recover_image=QPushButton('恢复已有图片');p.recover_image.clicked.connect(p.recover_pending_image)
    body=QHBoxLayout();body.setSpacing(12);box.addLayout(body,1)
    p.gallery=Filmstrip(vertical=True);p.gallery.setFixedWidth(108);p.gallery.setMinimumHeight(230);body.addWidget(p.gallery)
    p.gallery.can_reorder=lambda:bool(p.ui.detail) and p.ui.host.future is None and not p.runtime.running and not p.queue and not p.ui.copy.fill_locked and not p.ui.processing.running
    p.gallery.orderRequested.connect(p.ui.reorder_images);p.gallery.currentRowChanged.connect(p.select_slot);p.gallery.itemDoubleClicked.connect(lambda *_:p.enlarge())
    p.image_menu=ImageContextMenu(p.gallery,lambda:production_context(p.ui,p.gallery,p.slots),p.gallery.can_reorder,p.media_action,lambda value:p.flow.message.setText(value))
    center=QVBoxLayout();body.addLayout(center,1)
    p.photo=ImagePreview();p.photo.setMinimumSize(180,250);p.photo.setStyleSheet('background:#f7f7f7;border:1px solid #ddd;border-radius:4px;');center.addWidget(p.photo,1)
    controls=QHBoxLayout();center.addLayout(controls)
    p.show_original=button('按住看原图',lambda:None,controls);p.show_original.pressed.connect(p.photo.begin_compare);p.show_original.released.connect(p.photo.end_compare)
    button('放大对比',p.enlarge,controls);controls.addStretch()
    p.image_feedback_panel=QWidget();p.image_feedback_panel.setMinimumWidth(220);p.image_feedback_panel.setMaximumWidth(290);body.addWidget(p.image_feedback_panel)
    details=QVBoxLayout(p.image_feedback_panel);details.setContentsMargins(10,4,4,4)
    details.addWidget(label('顺序与封面'));order=QHBoxLayout();details.addLayout(order)
    for caption,kind in [('前移','previous'),('后移','next'),('设为封面','cover')]:button(caption,lambda _,k=kind:p.media_action(k),order)
    details.addWidget(label('成品版本'));p.versions=QComboBox();p.versions.setAccessibleName('当前图片与生成候选');p.versions.currentIndexChanged.connect(p.choose_image);details.addWidget(p.versions)
    details.addWidget(label('修改意见（始终从最初原图生成）'));p.image_feedback=QLineEdit();p.image_feedback.setAccessibleName('当前图片修改意见');p.image_feedback.setPlaceholderText('例如：保留发丝，调整耳饰比例');p.image_feedback.editingFinished.connect(p.save_image_feedback);details.addWidget(p.image_feedback)
    p.redo=QCheckBox('重做这张');p.redo.setToolTip('仅标记需要重新生成的图片，不是逐张审核。');p.redo.toggled.connect(p.mark_redo);details.addWidget(p.redo)
    p.redo_button=button('只重做已标记图片',p.redo_images,details,True)
    details.addWidget(label('缺图也可填写意见。标记多张后，可从底部统一继续生成。'));details.addStretch()
    return panel


def install_dock(flow):
    """Move real action widgets into one fixed footer without replacing their callbacks."""
    ft=flow.footer.layout()
    while ft.count():
        item=ft.takeAt(0)
        if item.widget():item.widget().hide()
    info=QVBoxLayout();flow.review_status=label();info.addWidget(flow.message);flow.message.show();info.addWidget(flow.review_status);ft.addLayout(info,1)
    actions=QVBoxLayout();flow.next_label=label('下一步');flow.next_label.setAlignment(Qt.AlignRight);actions.addWidget(flow.next_label)
    row=QHBoxLayout();actions.addLayout(row)
    p=flow.panel
    flow.use_current=button('使用当前文案',p.confirm_current_copy,row)
    for w in (p.generate,p.confirm_generate,p.adopt_images_button,p.recover_image,flow.primary):
        w.setProperty('primary',True);row.addWidget(w);w.hide()
    for w in (p.stop_button,flow.ui.processing.stop_button):row.addWidget(w);w.hide()
    ft.addLayout(actions)
    flow.ui.saved.setParent(flow.ui.copy);flow.ui.saved.hide()


def refresh_save_status(p):
    copy=p.ui.copy.save_status.text();media=p.ui.saved.text()
    failure=lambda value:any(word in value for word in ('失败','未完成','未保存','已变化','读取失败'))
    value=p.action_error if p.dirty and p.action_error else '候选有修改，正在等待保存…' if p.dirty else copy if failure(copy) or p.ui.copy.dirty else media if media else copy
    p.save_label.setText(value);p.save_label.setToolTip(value)
    p.save_label.setStyleSheet('color:#b42318;' if failure(value) else 'color:#666;')


def finish_workspace(flow):
    """Keep complete formal cleanup and review pages, with the same monochrome styling."""
    ui=flow.ui;ui.tasks.setProperty('monochrome',True)
    # Batch management stays reachable while leaving only task selection in the rail.
    layout=ui.task_pane.layout();extra=[]
    for index in (3,6):
        item=layout.itemAt(index)
        if item and item.layout():extra.append(item.layout())
    manage=button('管理清单',lambda:None,layout,True);menu=QMenu(manage);manage.setMenu(menu)
    for caption,callback in [('全选任务',lambda:ui.check_tasks(True)),('清空勾选',lambda:ui.check_tasks(False)),
        ('删除勾选任务',ui.delete_checked_tasks),('加入本次清单',ui.add_to_queue),('移出本次清单',ui.remove_from_queue)]:menu.addAction(caption,callback)
    for row in extra:
        for i in range(row.count()):
            if row.itemAt(i).widget():row.itemAt(i).widget().hide()
    ui.products.setFixedHeight(36);ui.summary.hide();flow.progress_label.hide()
    flow.panel.more.menu().addAction('当前商品任务统计',lambda:show_statistics(flow))
    flow.steps.layout().setContentsMargins(12,3,12,3)
    for b in flow.buttons:b.setMinimumHeight(36)
    flow.review_preview.layout().addWidget(flow.review_preview.gallery)
    flow.review_preview.issues.setStyleSheet('QFrame#reviewIssues {background:white;border:1px solid #bbb;border-radius:5px;}')
    flow.review_preview.image.setStyleSheet('background:#f7f7f7;border:1px solid #ddd;')
    flow.clean_cards.notice.setStyleSheet('color:#555;border:1px solid #ddd;border-radius:4px;padding:6px;')
    ui.processing.media.setStyleSheet('QLabel {color:#444;} QPushButton {color:#222;background:white;border:1px solid #ccc;}')
    if hasattr(ui.host,'navigation'):
        ui.host.navigation.header.setStyleSheet('QFrame#appHeader {background:white;border-bottom:1px solid #ddd;} QPushButton#primaryNav:checked {color:#111;background:white;border-bottom:2px solid #222;} QPushButton#primaryNav:focus {border-color:#333;}')


def show_statistics(flow):
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.information(flow.ui,'当前商品任务统计',flow.ui.summary.text())


def update_dock(flow,stage,available,busy):
    p=flow.panel;index=flow.index;view=p.pages.currentIndex()
    for b in (p.generate,p.confirm_generate,p.adopt_images_button,p.recover_image,flow.primary):b.hide()
    flow.use_current.hide();flow.primary_action='';selected=None
    flow.review_status.setText('文案 '+('已确认' if stage['copy'] else '待确认')+'　图片 '+('整组已确认' if stage['images'] else f"{len(p.slots)-len(stage['missing'])}/{len(p.slots)} 完成"))
    if index==0:
        if busy:pass
        elif view==0:
            if stage['reviewing']:selected=p.confirm_generate
            elif not stage['copy']:
                selected=p.generate;flow.use_current.show();flow.use_current.setEnabled(available)
            else:
                selected=flow.primary;flow.primary_action='images';selected.setText('去处理图片')
        elif not stage['copy']:
            selected=flow.primary;flow.primary_action='copy';selected.setText('去确认文案')
        elif not p.slots:
            selected=flow.primary;flow.primary_action='import';selected.setText('导入图片')
        elif p.pending_image:selected=p.recover_image
        elif stage['pending']:selected=p.confirm_generate
        elif not stage['images']:selected=p.adopt_images_button
        else:
            selected=flow.primary;flow.primary_action='clean';selected.setText('进入去暗水印')
    else:selected=flow.primary
    if selected:
        selected.setText(selected.text().removesuffix('  →')+'  →');selected.show()
        if index==0:selected.setEnabled(available and not busy)
    p.stop_button.setVisible(bool(p.runtime.running or p.queue));p.stop_button.setEnabled(bool(p.runtime.running or p.queue))
    flow.next_label.setVisible(selected is not None)
    flow.review_status.setVisible(bool(flow.ui.detail))
    flow.message.show();p.image_error.hide()
    if index==0 and not busy:
        error=p.action_error or (p.batch['message'] if p.batch and p.batch['state'] in ('failed','interrupted','stopped') else '')
        if error:flow.message.setText(error)
        elif not p.legacy_input_note and not(p.batch and p.batch['state']=='needs_input'):
            if p.pending_image:hint='已有生成图片待接收，请先恢复；不会重新生成。'
            elif selected is p.generate:hint='检查原文，生成候选；也可明确选择使用当前文案。'
            elif selected is p.confirm_generate:hint='检查候选后确认文案，保留已完成图片。' if stage['reviewing'] else f"还有 {len(stage['pending'])} 张待处理，可先填写意见再继续生成。"
            elif selected is p.adopt_images_button:hint='核对封面、顺序和全部图片，然后一次确认整组。'
            elif flow.primary_action=='copy':hint='请先确认当前文案，再继续图片处理。'
            elif flow.primary_action=='import':hint='当前没有图片，请先导入，或从图片工具恢复已移除图片。'
            elif flow.primary_action=='images':hint='文案已确认，下一步检查图片。'
            else:hint='文案和整组图片均已确认，可以进入去暗水印。'
            flow.message.setText(hint)
        flow.message.setStyleSheet('color:#b42318;' if error else 'color:#444;')
        if error and view==1:
            p.image_error.setText(error);p.image_error.show();flow.message.hide()
    refresh_save_status(p)
