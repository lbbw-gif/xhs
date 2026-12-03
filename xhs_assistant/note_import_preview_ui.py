"""Pre-import preview and pre-editing workbench for benchmark notes (Excel + ZIP)."""
from __future__ import annotations

from zipfile import ZipFile

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .importers import NOTE_IMAGE_ORDER_WARNING, Candidate, ImageInput, note_fingerprint

AUTO_WARNINGS = {'缺标题', '缺正文', '无图片，可稍后补充'}
EXCLUDED_REASON_LABELS = {
    'import_skipped': '曾在导入筛选中剔除',
    'deleted': '曾在对标笔记中删除',
    'peer_dismissed': '曾在批量采集中删除',
}


def _small_button(text, slot, layout, *, tooltip=''):
    btn = QPushButton(text)
    btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    btn.clicked.connect(slot)
    if tooltip:
        btn.setToolTip(tooltip)
    layout.addWidget(btn)
    return btn


class _ThumbnailCache:
    """In-memory thumbnail cache that opens each ZIP archive at most once per batch."""

    def __init__(self, thumb_size=480):
        self.thumb_size = thumb_size
        self._thumbs: dict[tuple[str, str, str], QPixmap] = {}

    @staticmethod
    def _key(image: ImageInput) -> tuple[str, str, str]:
        return (image.location, image.member, image.digest)

    def _decode_thumb(self, data: bytes) -> QPixmap:
        pix = QPixmap()
        if data and pix.loadFromData(data):
            return pix.scaled(
                self.thumb_size,
                self.thumb_size,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        return QPixmap()

    def load_batch(self, images: list[ImageInput]) -> list[QPixmap]:
        missing_zip: dict[str, list[ImageInput]] = {}
        missing_files: list[ImageInput] = []
        for image in images:
            key = self._key(image)
            if key in self._thumbs:
                continue
            if image.member:
                missing_zip.setdefault(image.location, []).append(image)
            else:
                missing_files.append(image)

        for zip_path, group in missing_zip.items():
            try:
                with ZipFile(zip_path) as archive:
                    for image in group:
                        try:
                            data = archive.read(image.member)
                        except Exception:
                            data = b''
                        self._thumbs[self._key(image)] = self._decode_thumb(data)
            except Exception:
                for image in group:
                    self._thumbs[self._key(image)] = QPixmap()

        for image in missing_files:
            try:
                data = image.read()
            except Exception:
                data = b''
            self._thumbs[self._key(image)] = self._decode_thumb(data)

        return [self._thumbs.get(self._key(image), QPixmap()) for image in images]

    @staticmethod
    def load_full(image: ImageInput) -> QPixmap:
        pix = QPixmap()
        try:
            data = image.read()
        except Exception:
            return pix
        if data:
            pix.loadFromData(data)
        return pix


class NoteImportDraft:
    """Mutable in-memory pre-edit state for one Candidate note."""

    def __init__(self, candidate: Candidate, index: int):
        self.candidate = candidate
        self.index = index
        self.orig_title = candidate.title
        self.orig_body = candidate.body
        self.orig_body_display = candidate.body.replace('\\n', '\n')
        self.orig_topics = candidate.topics
        self.orig_link = candidate.link
        self.orig_images = list(candidate.images)
        self.orig_warnings = list(candidate.warnings)
        self.orig_fingerprint = candidate.fingerprint
        self.orig_status = candidate.status
        self.orig_selected = bool(candidate.selected)
        self.previously_excluded = bool(getattr(candidate, 'previously_excluded', False))
        self.excluded_reason = getattr(candidate, 'excluded_reason', '') or ''
        base_sampling = getattr(candidate, 'existing_sampling', None) or getattr(candidate, 'sampling', None) or {}
        self.orig_sampling = {
            'title': bool(base_sampling.get('title', True)),
            'body': bool(base_sampling.get('body', True)),
        }

        self.selected = self.orig_selected
        self.title = self.orig_title
        self.body_display = self.orig_body_display
        self.topics = self.orig_topics
        self.link = self.orig_link
        self.images = list(self.orig_images)
        self.removed_images: list[ImageInput] = []
        self.sampling = dict(self.orig_sampling)

    def raw_body(self) -> str:
        if self.body_display == self.orig_body_display:
            return self.orig_body
        return self.body_display

    @property
    def is_content_modified(self) -> bool:
        return (
            self.title != self.orig_title
            or self.body_display != self.orig_body_display
            or self.topics != self.orig_topics
            or self.link != self.orig_link
            or self.images != self.orig_images
        )

    @property
    def is_modified(self) -> bool:
        return self.is_content_modified or self.sampling != self.orig_sampling

    def current_warnings(self) -> list[str]:
        if not self.is_content_modified:
            return list(self.orig_warnings)
        warnings = [w for w in self.orig_warnings if w not in AUTO_WARNINGS]
        if not self.title.strip():
            warnings.append('缺标题')
        if not self.body_display.strip():
            warnings.append('缺正文')
        if not self.images and not any(
            w.startswith(('缺附件', '重名附件', '附件名未匹配')) for w in warnings
        ):
            warnings.append('无图片，可稍后补充')
        return warnings

    def current_fingerprint(self) -> str:
        if not self.is_content_modified:
            return self.orig_fingerprint
        return note_fingerprint(
            self.title,
            self.raw_body(),
            self.topics,
            self.link,
            self.images,
            self.current_warnings(),
        )

    def effective_status(self) -> str:
        if self.previously_excluded and not self.candidate.existing_note_id:
            if not self.selected:
                return '曾剔除，跳过'
            return '重新导入（已编辑）' if self.is_content_modified else '重新导入（曾剔除）'
        if not self.is_content_modified:
            if self.orig_status in ('重复，跳过', '本批重复') and self.sampling != self.orig_sampling:
                return '仅更新随机池'
            return self.orig_status
        fp = self.current_fingerprint()
        if self.candidate.existing_note_id:
            if fp in self.candidate.existing_fingerprints:
                return '仅更新随机池' if self.sampling != self.orig_sampling else '重复，跳过'
            return '新增来源版本（已编辑）'
        return '新增（已编辑）'

    def is_duplicate(self) -> bool:
        return self.effective_status() in ('重复，跳过', '本批重复')

    def is_excluded_skip(self) -> bool:
        return self.effective_status() == '曾剔除，跳过'

    def is_auto_skipped(self) -> bool:
        return self.is_duplicate() or self.is_excluded_skip()

    def will_record_exclusion(self) -> bool:
        return (
            not self.selected
            and not self.candidate.existing_note_id
            and not self.previously_excluded
            and self.orig_selected
            and self.orig_status != '本批重复'
        )

    def excluded_reason_label(self) -> str:
        return EXCLUDED_REASON_LABELS.get(self.excluded_reason, '')

    def remove_image_indices(self, indices: list[int]) -> int:
        valid = sorted({i for i in indices if 0 <= i < len(self.images)}, reverse=True)
        for i in valid:
            self.removed_images.append(self.images.pop(i))
        return len(valid)

    def restore_removed_images(self) -> int:
        if not self.removed_images:
            return 0
        orig_pos = {id(img): pos for pos, img in enumerate(self.orig_images)}
        restored = sorted(self.removed_images, key=lambda img: orig_pos.get(id(img), len(self.orig_images)))
        for img in restored:
            target_orig = orig_pos.get(id(img), len(self.orig_images))
            insert_at = 0
            for idx, existing in enumerate(self.images):
                if orig_pos.get(id(existing), -1) < target_orig:
                    insert_at = idx + 1
            self.images.insert(insert_at, img)
        count = len(restored)
        self.removed_images.clear()
        return count

    def move_image(self, index: int, delta: int) -> int:
        target = index + delta
        if 0 <= index < len(self.images) and 0 <= target < len(self.images):
            self.images[index], self.images[target] = self.images[target], self.images[index]
            return target
        return index

    def reset_all(self):
        self.title = self.orig_title
        self.body_display = self.orig_body_display
        self.topics = self.orig_topics
        self.link = self.orig_link
        self.images = list(self.orig_images)
        self.removed_images.clear()
        self.sampling = dict(self.orig_sampling)
        self.selected = self.orig_selected

    def apply_to_candidate(self):
        self.candidate.selected = bool(self.selected)
        self.candidate.title = self.title
        self.candidate.body = self.raw_body()
        self.candidate.topics = self.topics
        self.candidate.link = self.link
        self.candidate.images = list(self.images)
        self.candidate.warnings = self.current_warnings()
        self.candidate.fingerprint = self.current_fingerprint()
        self.candidate.status = self.effective_status()
        self.candidate.record_exclusion = self.will_record_exclusion()
        self.candidate.sampling = {
            field: bool(self.sampling[field])
            for field in ('title', 'body')
            if self.sampling[field] != self.orig_sampling[field]
        }


class ImageZoomDialog(QDialog):
    """Large image lightbox with prev/next navigation for pre-import inspection."""

    def __init__(self, parent, images: list[ImageInput], start_index: int, cache: _ThumbnailCache):
        super().__init__(parent)
        self.images = list(images)
        self.index = max(0, min(start_index, len(self.images) - 1))
        self.cache = cache
        self.setWindowTitle('图片大图预览')
        self.resize(900, 820)

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.caption = QLabel()
        self.caption.setTextFormat(Qt.PlainText)
        top.addWidget(self.caption, 1)
        self.prev_button = _small_button('上一张', lambda: self.step(-1), top)
        self.next_button = _small_button('下一张', lambda: self.step(1), top)
        layout.addLayout(top)

        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignCenter)
        self.canvas.setMinimumSize(400, 400)
        layout.addWidget(self.canvas, 1)

        QShortcut(QKeySequence(Qt.Key_Left), self, activated=lambda: self.step(-1))
        QShortcut(QKeySequence(Qt.Key_Right), self, activated=lambda: self.step(1))
        self._render()

    def step(self, delta: int):
        target = self.index + delta
        if 0 <= target < len(self.images):
            self.index = target
            self._render()

    def _render(self):
        image = self.images[self.index]
        self.caption.setText(f'第 {self.index + 1} / {len(self.images)} 张 · {image.name}')
        self.prev_button.setEnabled(self.index > 0)
        self.next_button.setEnabled(self.index + 1 < len(self.images))
        pix = self.cache.load_full(image)
        if pix.isNull():
            self.canvas.setPixmap(QPixmap())
            self.canvas.setText('无法读取该图片')
        else:
            self.canvas.setText('')
            self.canvas.setPixmap(pix.scaled(840, 720, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class PreviewImageGallery(QListWidget):
    """Multi-select thumbnail gallery that scales thumbnails to use available space."""

    delete_requested = Signal()

    MIN_ICON = 185
    MAX_ICON = 380
    PAD_W = 20
    PAD_H = 34

    def __init__(self, cache: _ThumbnailCache):
        super().__init__()
        self.cache = cache
        self._images: list[ImageInput] = []
        self._icon_side = 0
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setResizeMode(QListWidget.Adjust)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setMinimumHeight(230)
        self.itemDoubleClicked.connect(self._enlarge)
        self._apply_icon_side(210)

    def _apply_icon_side(self, side: int):
        if side == self._icon_side:
            return
        self._icon_side = side
        self.setIconSize(QSize(side, side))
        self.setGridSize(QSize(side + self.PAD_W, side + self.PAD_H))

    def _compute_icon_side(self) -> int:
        vw = max(0, self.viewport().width() - 16)
        vh = max(0, self.viewport().height() - 12)
        if vw < 200 or vh < 180:
            return 210
        count = max(1, len(self._images))

        best = self.MIN_ICON
        max_rows = 1 if count <= 2 else (2 if count <= 10 else 3)
        for rows in range(1, max_rows + 1):
            cols = (count + rows - 1) // rows
            avail_w = (vw // cols) - self.PAD_W
            avail_h = (vh // rows) - self.PAD_H
            side = min(avail_w, avail_h, self.MAX_ICON)
            if side > best:
                best = side
        return max(self.MIN_ICON, min(self.MAX_ICON, best))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_icon_side(self._compute_icon_side())

    def set_image_inputs(self, images: list[ImageInput], *, select_row: int = -1):
        self._images = list(images)
        self._apply_icon_side(self._compute_icon_side())
        with QSignalBlocker(self):
            self.clear()
            pixmaps = self.cache.load_batch(self._images)
            for idx, (image, pix) in enumerate(zip(self._images, pixmaps), 1):
                item = QListWidgetItem(QIcon(pix) if not pix.isNull() else QIcon(), str(idx))
                item.setTextAlignment(Qt.AlignHCenter | Qt.AlignBottom)
                item.setToolTip(f'第 {idx} 张 · {image.name}\n双击查看大图，选中后可移除或调序')
                item.setData(Qt.UserRole, idx - 1)
                self.addItem(item)
            if 0 <= select_row < self.count():
                self.setCurrentRow(select_row)

    def selected_indices(self) -> list[int]:
        return sorted({index.row() for index in self.selectedIndexes()})

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_indices():
            self.delete_requested.emit()
            return
        super().keyPressEvent(event)

    def _enlarge(self, item: QListWidgetItem):
        row = self.row(item)
        if 0 <= row < len(self._images):
            ImageZoomDialog(self, self._images, row, self.cache).exec()


class NoteImportWorkbench(QWidget):
    """Left-right split pre-import screening and editing workbench for benchmark notes."""

    state_changed = Signal()

    FILTER_PENDING = '待筛选'
    FILTER_SELECTED = '将导入'
    FILTER_WARNINGS = '需核对'
    FILTER_DUPLICATES = '重复跳过'
    FILTER_EXCLUDED = '曾剔除'

    def __init__(self, items: list[Candidate], track_name: str, parent=None):
        super().__init__(parent)
        self.track_name = track_name
        self.drafts = [NoteImportDraft(item, idx) for idx, item in enumerate(items)]
        self.cache = _ThumbnailCache()
        self._current_draft: NoteImportDraft | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        top_bar = QHBoxLayout()
        hint = QLabel('导入前可逐篇预览图片与文案、剔除不需要的笔记或图片、修改标题/正文/标签。原 Excel 和 ZIP 不会被改动。')
        hint.setWordWrap(True)
        hint.setObjectName('muted')
        top_bar.addWidget(hint, 1)
        self.stats_label = QLabel()
        self.stats_label.setTextFormat(Qt.PlainText)
        self.stats_label.setObjectName('shopBadge')
        top_bar.addWidget(self.stats_label)
        root.addLayout(top_bar)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # Left pane: screening list
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText('搜索标题、ID、正文或标签')
        self.search_input.setClearButtonEnabled(True)
        lv.addWidget(self.search_input)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.filter_combo = QComboBox()
        self.filter_combo.addItems([
            self.FILTER_PENDING,
            self.FILTER_SELECTED,
            self.FILTER_WARNINGS,
            self.FILTER_DUPLICATES,
            self.FILTER_EXCLUDED,
        ])
        filter_row.addWidget(self.filter_combo)
        self.select_all_button = _small_button('全选当前', lambda: self._set_visible_checked(True), filter_row)
        self.clear_selection_button = _small_button('清空勾选', lambda: self._set_visible_checked(False), filter_row)
        self.select_new_only_button = _small_button('仅选新增', self._select_new_only, filter_row)
        lv.addLayout(filter_row)

        self.note_list = QListWidget()
        self.note_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lv.addWidget(self.note_list, 1)
        splitter.addWidget(left)

        # Right pane: pre-editing form + image gallery
        right = QFrame()
        right.setObjectName('workspaceCard')
        rv = QVBoxLayout(right)
        rv.setContentsMargins(14, 12, 14, 12)
        rv.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.header_info = QLabel('请从左侧选择一篇笔记')
        self.header_info.setTextFormat(Qt.PlainText)
        self.header_info.setWordWrap(True)
        header.addWidget(self.header_info, 1)
        self.prev_button = _small_button('上一篇', lambda: self._step_list(-1), header)
        self.next_button = _small_button('下一篇', lambda: self._step_list(1), header)
        self.skip_next_button = _small_button(
            '跳过并看下一篇',
            self._skip_and_next,
            header,
            tooltip='取消勾选当前笔记，并自动切到下一篇',
        )
        self.reset_note_button = _small_button(
            '还原本篇',
            self._reset_current_note,
            header,
            tooltip='恢复本篇笔记导入解析时的原始文案、图片与随机池设置',
        )
        rv.addLayout(header)

        self.warning_label = QLabel()
        self.warning_label.setTextFormat(Qt.PlainText)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            'background: #FFF7E6; color: #8A5300; border: 1px solid #F0D29A; '
            'border-radius: 6px; padding: 6px 10px;'
        )
        self.warning_label.hide()
        rv.addWidget(self.warning_label)

        form = QFormLayout()
        form.setSpacing(8)
        rv.addLayout(form)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText('输入或修改笔记标题')
        self.body_edit = QPlainTextEdit()
        self.body_edit.setPlaceholderText('输入或修改笔记正文')
        self.body_edit.setMinimumHeight(110)
        self.body_edit.setMaximumHeight(165)
        self.topics_edit = QPlainTextEdit()
        self.topics_edit.setPlaceholderText('多个标签用逗号或换行分隔')
        self.topics_edit.setMaximumHeight(54)
        self.link_edit = QLineEdit()
        self.link_edit.setPlaceholderText('笔记来源链接')

        self.sampling_buttons: dict[str, QPushButton] = {}
        self.sampling_labels: dict[str, QLabel] = {}
        for label, field_widget, sampling_key in (
            ('标题', self.title_edit, 'title'),
            ('正文', self.body_edit, 'body'),
            ('标签', self.topics_edit, None),
            ('来源', self.link_edit, None),
        ):
            field_widget.setAccessibleName(label)
            if sampling_key:
                row = QWidget()
                row.setStyleSheet('background: transparent;')
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(8)
                line.addWidget(field_widget, 1)
                hint_label = QLabel('参与随机')
                hint_label.setTextFormat(Qt.PlainText)
                hint_label.setObjectName('muted')
                toggle = QPushButton('移出随机池')
                toggle.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
                toggle.setAccessibleName(label + '随机资格')
                toggle.setToolTip('设置后，导入入库时会同步将该字段移出/恢复随机池')
                toggle.clicked.connect(lambda checked=False, k=sampling_key: self._toggle_sampling(k))
                if sampling_key == 'title':
                    line.addWidget(hint_label)
                    line.addWidget(toggle)
                else:
                    controls = QVBoxLayout()
                    controls.setContentsMargins(0, 0, 0, 0)
                    controls.setSpacing(4)
                    controls.addWidget(hint_label)
                    controls.addWidget(toggle)
                    controls.addStretch()
                    line.addLayout(controls)
                self.sampling_buttons[sampling_key] = toggle
                self.sampling_labels[sampling_key] = hint_label
                form.addRow(label, row)
            else:
                form.addRow(label, field_widget)

        img_header = QHBoxLayout()
        img_header.setSpacing(6)
        self.image_summary_label = QLabel('来源图片')
        self.image_summary_label.setTextFormat(Qt.PlainText)
        img_header.addWidget(self.image_summary_label, 1)
        self.remove_image_button = _small_button(
            '移除选中图片',
            self._remove_selected_images,
            img_header,
            tooltip='从待导入列表中移除选中的一张或多张图片（不删除原 ZIP 里的文件）',
        )
        self.move_left_button = _small_button('前移', lambda: self._move_selected_image(-1), img_header)
        self.move_right_button = _small_button('后移', lambda: self._move_selected_image(1), img_header)
        self.restore_images_button = _small_button(
            '恢复已移除',
            self._restore_removed_images,
            img_header,
            tooltip='将本篇刚才移除的图片全部恢复回来',
        )
        rv.addLayout(img_header)

        img_tip = QLabel('支持 Ctrl / Shift 多选图片移除（或按 Delete 键）；双击缩略图可查看大图。')
        img_tip.setObjectName('muted')
        rv.addWidget(img_tip)

        self.image_gallery = PreviewImageGallery(self.cache)
        rv.addWidget(self.image_gallery, 1)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 920])

        # Wire signals
        self.search_input.textChanged.connect(self.rebuild_list)
        self.filter_combo.currentIndexChanged.connect(self.rebuild_list)
        self.note_list.currentRowChanged.connect(self._on_current_row_changed)
        self.note_list.itemChanged.connect(self._on_list_item_changed)
        self.title_edit.textChanged.connect(self._on_fields_edited)
        self.body_edit.textChanged.connect(self._on_fields_edited)
        self.topics_edit.textChanged.connect(self._on_fields_edited)
        self.link_edit.textChanged.connect(self._on_fields_edited)
        self.image_gallery.itemSelectionChanged.connect(self._update_image_controls)
        self.image_gallery.delete_requested.connect(self._remove_selected_images)

        self.rebuild_list()
        if self.note_list.count() > 0:
            self.note_list.setCurrentRow(0)
        else:
            self._show_draft(None)
        self._refresh_summary()

    # -- Queries / commit helpers --

    def selected_count(self) -> int:
        return sum(1 for d in self.drafts if d.selected)

    def modified_count(self) -> int:
        return sum(1 for d in self.drafts if d.is_modified)

    def has_modifications(self) -> bool:
        return any(d.is_modified or d.selected != d.orig_selected for d in self.drafts)

    def import_counts(self) -> dict[str, int]:
        seen_selected: set[tuple[str, str]] = set()
        imported_source_keys: set[str] = set()
        new_count = 0
        version_count = 0
        sampling_only = 0
        dup_selected = 0
        selected_total = 0
        for draft in self.drafts:
            if not draft.selected:
                continue
            selected_total += 1
            fp = draft.current_fingerprint()
            key = (draft.candidate.source_key, fp)
            if draft.candidate.existing_note_id and (
                not draft.is_content_modified
                or fp in draft.candidate.existing_fingerprints
            ):
                imported_source_keys.add(draft.candidate.source_key)
                if draft.sampling != draft.orig_sampling:
                    sampling_only += 1
                else:
                    dup_selected += 1
                continue
            if key in seen_selected:
                if draft.sampling != draft.orig_sampling:
                    sampling_only += 1
                else:
                    dup_selected += 1
                continue
            seen_selected.add(key)
            if draft.candidate.source_key:
                imported_source_keys.add(draft.candidate.source_key)
            if draft.candidate.existing_note_id:
                version_count += 1
            else:
                new_count += 1
        newly_excluded_keys = {
            draft.candidate.source_key
            for draft in self.drafts
            if draft.will_record_exclusion()
            and draft.candidate.source_key
            and draft.candidate.source_key not in imported_source_keys
        }
        excluded_skipped = sum(1 for d in self.drafts if d.is_excluded_skip())
        dup_skipped = sum(1 for d in self.drafts if d.is_duplicate())
        total = len(self.drafts)
        effective = new_count + version_count + sampling_only
        skipped = total - effective
        return {
            'total': total,
            'selected': selected_total,
            'effective': effective,
            'new': new_count,
            'version': version_count,
            'sampling_only': sampling_only,
            'dup_selected': dup_selected,
            'skipped': skipped,
            'newly_excluded': len(newly_excluded_keys),
            'excluded_skipped': excluded_skipped,
            'dup_skipped': dup_skipped,
        }

    def commit_summary_text(self) -> str:
        counts = self.import_counts()
        imported = counts['new'] + counts['version']
        if imported:
            parts = [f'共 {counts["total"]} 篇，将导入 {imported} 篇到「{self.track_name}」']
            if counts['sampling_only']:
                parts.append(f'，另仅更新随机池 {counts["sampling_only"]} 篇')
        elif counts['sampling_only']:
            parts = [f'共 {counts["total"]} 篇，将仅更新随机池 {counts["sampling_only"]} 篇']
        elif counts['newly_excluded']:
            parts = [f'共 {counts["total"]} 篇，不导入新笔记，将记住剔除 {counts["newly_excluded"]} 篇']
        else:
            parts = [f'共 {counts["total"]} 篇，将导入 0 篇到「{self.track_name}」']
        detail = []
        if counts['new']:
            detail.append(f'新增 {counts["new"]} 篇')
        if counts['version']:
            detail.append(f'新增版本 {counts["version"]} 篇')
        if counts['sampling_only']:
            detail.append(f'仅更新随机池 {counts["sampling_only"]} 篇')
        if counts['newly_excluded'] and (imported or counts['sampling_only']):
            detail.append(f'记住剔除 {counts["newly_excluded"]} 篇')
        if counts['excluded_skipped']:
            detail.append(f'曾剔除跳过 {counts["excluded_skipped"]} 篇')
        if counts['skipped']:
            detail.append(f'跳过 {counts["skipped"]} 篇')
        if detail:
            parts.append('（' + '，'.join(detail) + '）')
        return ''.join(parts)

    def apply_all(self) -> list[Candidate]:
        for draft in self.drafts:
            draft.apply_to_candidate()
        return [draft.candidate for draft in self.drafts]

    # -- List rendering & filtering --

    def _matches_filter(self, draft: NoteImportDraft) -> bool:
        query = self.search_input.text().strip().casefold()
        if query:
            haystack = ' '.join((
                draft.candidate.external_id,
                draft.title,
                draft.body_display,
                draft.topics,
                draft.link,
            )).casefold()
            if query not in haystack:
                return False
        mode = self.filter_combo.currentText()
        if mode == self.FILTER_PENDING:
            return not draft.is_auto_skipped()
        if mode == self.FILTER_SELECTED:
            return draft.selected
        if mode == self.FILTER_WARNINGS:
            return bool(draft.current_warnings())
        if mode == self.FILTER_DUPLICATES:
            return draft.is_duplicate() or draft.orig_status in ('重复，跳过', '本批重复')
        if mode == self.FILTER_EXCLUDED:
            return draft.previously_excluded
        return True

    def _format_list_item(self, item: QListWidgetItem, draft: NoteImportDraft):
        title = draft.title.strip() or '无标题'
        if len(title) > 36:
            title = title[:36] + '…'
        meta = [f'{len(draft.images)} 张图', draft.effective_status()]
        if draft.is_modified:
            meta.append('已修改')
        warnings = draft.current_warnings()
        if warnings:
            meta.append('需核对')
        item.setText(title + '\n' + ' · '.join(meta))
        item.setCheckState(Qt.Checked if draft.selected else Qt.Unchecked)
        item.setForeground(QColor('#243247') if draft.selected else QColor('#8A9792'))
        tip_lines = [
            draft.title or '无标题',
            f'ID：{draft.candidate.external_id or "无"}',
            f'状态：{draft.effective_status()} · 图片：{len(draft.images)} 张',
        ]
        reason_label = draft.excluded_reason_label()
        if draft.previously_excluded and reason_label:
            tip_lines.append('历史记录：' + reason_label)
        if warnings:
            tip_lines.append('需核对：' + '；'.join(warnings))
        item.setToolTip('\n'.join(tip_lines))

    def rebuild_list(self, *_):
        active_index = self._current_draft.index if self._current_draft else None
        with QSignalBlocker(self.note_list):
            self.note_list.clear()
            restore_row = -1
            for draft in self.drafts:
                if not self._matches_filter(draft):
                    continue
                item = QListWidgetItem()
                item.setData(Qt.UserRole, draft.index)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                self._format_list_item(item, draft)
                self.note_list.addItem(item)
                if active_index is not None and draft.index == active_index:
                    restore_row = self.note_list.count() - 1
            if restore_row >= 0:
                self.note_list.setCurrentRow(restore_row)
            elif self.note_list.count() > 0:
                self.note_list.setCurrentRow(0)
        self._on_current_row_changed(self.note_list.currentRow())

    def _sync_current_list_item(self):
        draft = self._current_draft
        if draft is None:
            return
        with QSignalBlocker(self.note_list):
            for row in range(self.note_list.count()):
                item = self.note_list.item(row)
                if item.data(Qt.UserRole) == draft.index:
                    self._format_list_item(item, draft)
                    break

    def _on_list_item_changed(self, item: QListWidgetItem):
        idx = item.data(Qt.UserRole)
        if idx is None or not 0 <= idx < len(self.drafts):
            return
        draft = self.drafts[idx]
        draft.selected = item.checkState() == Qt.Checked
        with QSignalBlocker(self.note_list):
            self._format_list_item(item, draft)
        if draft is self._current_draft:
            self._refresh_right_meta()
        self._refresh_summary()

    def _set_visible_checked(self, checked: bool):
        with QSignalBlocker(self.note_list):
            for row in range(self.note_list.count()):
                item = self.note_list.item(row)
                draft = self.drafts[item.data(Qt.UserRole)]
                if checked and NOTE_IMAGE_ORDER_WARNING in draft.orig_warnings:
                    continue
                draft.selected = checked
                self._format_list_item(item, draft)
        self._refresh_right_meta()
        self._refresh_summary()

    def _select_new_only(self):
        with QSignalBlocker(self.note_list):
            for row in range(self.note_list.count()):
                item = self.note_list.item(row)
                draft = self.drafts[item.data(Qt.UserRole)]
                draft.selected = not draft.is_auto_skipped() and not draft.previously_excluded and not draft.current_warnings()
                self._format_list_item(item, draft)
        self._refresh_right_meta()
        self._refresh_summary()

    # -- Right pane display & editing --

    def _on_current_row_changed(self, row: int):
        if 0 <= row < self.note_list.count():
            idx = self.note_list.item(row).data(Qt.UserRole)
            self._show_draft(self.drafts[idx])
        else:
            self._show_draft(None)

    def _show_draft(self, draft: NoteImportDraft | None):
        self._current_draft = draft
        has_draft = draft is not None
        for widget in (self.title_edit, self.body_edit, self.topics_edit, self.link_edit, self.image_gallery):
            widget.setEnabled(has_draft)
        for btn in self.sampling_buttons.values():
            btn.setEnabled(has_draft)
        if not has_draft:
            if (self.filter_combo.currentText() == self.FILTER_PENDING
                    and not self.search_input.text().strip()
                    and self.drafts):
                dup_skip = sum(1 for d in self.drafts if d.is_duplicate())
                excl_skip = sum(1 for d in self.drafts if d.is_excluded_skip())
                skip_parts = []
                if dup_skip:
                    skip_parts.append(f'重复 {dup_skip} 篇')
                if excl_skip:
                    skip_parts.append(f'曾剔除 {excl_skip} 篇')
                detail = '（' + '、'.join(skip_parts) + '）' if skip_parts else ''
                self.header_info.setText(
                    f'本批共 {len(self.drafts)} 篇，已全部自动跳过{detail}；可切换左侧筛选查看或重新勾选。'
                )
            else:
                self.header_info.setText('当前筛选条件下没有笔记')
            self.warning_label.hide()
            with QSignalBlocker(self.title_edit), QSignalBlocker(self.body_edit), \
                    QSignalBlocker(self.topics_edit), QSignalBlocker(self.link_edit):
                self.title_edit.clear()
                self.body_edit.clear()
                self.topics_edit.clear()
                self.link_edit.clear()
            self.image_gallery.set_image_inputs([])
            self.image_summary_label.setText('来源图片')
            self._update_nav_buttons()
            self._update_image_controls()
            return

        with QSignalBlocker(self.title_edit), QSignalBlocker(self.body_edit), \
                QSignalBlocker(self.topics_edit), QSignalBlocker(self.link_edit):
            self.title_edit.setText(draft.title)
            self.body_edit.setPlainText(draft.body_display)
            self.topics_edit.setPlainText(draft.topics)
            self.link_edit.setText(draft.link)

        self.image_gallery.set_image_inputs(draft.images)
        self._refresh_right_meta()
        self._update_nav_buttons()
        self._update_image_controls()

    def _refresh_right_meta(self):
        draft = self._current_draft
        if draft is None:
            return
        pos = self.note_list.currentRow() + 1
        visible_total = self.note_list.count()
        meta = [
            f'第 {pos} / {visible_total} 篇',
            f'ID：{draft.candidate.external_id or "无"}',
            f'状态：{draft.effective_status()}',
        ]
        reason_label = draft.excluded_reason_label()
        if draft.previously_excluded and reason_label:
            meta.append(reason_label)
        if draft.is_modified:
            meta.append('已修改')
        self.header_info.setText(' · '.join(meta))

        warnings = draft.current_warnings()
        if warnings:
            self.warning_label.setText('需核对：' + '；'.join(warnings))
            self.warning_label.show()
        else:
            self.warning_label.hide()

        for field, btn in self.sampling_buttons.items():
            enabled = draft.sampling.get(field, True)
            btn.setText('移出随机池' if enabled else '恢复随机')
            self.sampling_labels[field].setText('参与随机' if enabled else '已移出随机池')

        img_parts = [f'来源图片：保留 {len(draft.images)} 张']
        if draft.removed_images:
            img_parts.append(f'已移除 {len(draft.removed_images)} 张')
        if draft.candidate.image_match:
            img_parts.append(draft.candidate.image_match)
        self.image_summary_label.setText(' · '.join(img_parts))
        self.reset_note_button.setEnabled(draft.is_modified or draft.selected != draft.orig_selected)

    def _after_draft_edited(self, was_auto_skipped: bool):
        draft = self._current_draft
        if draft is None:
            return
        # If an originally duplicate/previously-excluded note was edited so it now differs from existing,
        # auto-check it so the user's pre-edit takes effect unless they explicitly uncheck it.
        if was_auto_skipped and not draft.selected:
            if draft.previously_excluded or not draft.is_duplicate():
                draft.selected = True
        self._refresh_right_meta()
        self._sync_current_list_item()
        self._refresh_summary()

    def _on_fields_edited(self):
        draft = self._current_draft
        if draft is None:
            return
        was_skipped = draft.is_auto_skipped()
        draft.title = self.title_edit.text()
        draft.body_display = self.body_edit.toPlainText()
        draft.topics = self.topics_edit.toPlainText()
        draft.link = self.link_edit.text()
        self._after_draft_edited(was_skipped)

    def _toggle_sampling(self, field: str):
        draft = self._current_draft
        if draft is None:
            return
        was_sampling_only = draft.effective_status() == '仅更新随机池'
        draft.sampling[field] = not draft.sampling.get(field, True)
        status = draft.effective_status()
        if status == '仅更新随机池':
            draft.selected = True
        elif was_sampling_only and draft.is_duplicate() and not draft.orig_selected:
            draft.selected = False
        self._refresh_right_meta()
        self._sync_current_list_item()
        self._refresh_summary()

    def _remove_selected_images(self):
        draft = self._current_draft
        if draft is None:
            return
        indices = self.image_gallery.selected_indices()
        if not indices:
            return
        was_skipped = draft.is_auto_skipped()
        first = indices[0]
        draft.remove_image_indices(indices)
        next_row = min(first, len(draft.images) - 1) if draft.images else -1
        self.image_gallery.set_image_inputs(draft.images, select_row=next_row)
        self._update_image_controls()
        self._after_draft_edited(was_skipped)

    def _move_selected_image(self, delta: int):
        draft = self._current_draft
        if draft is None:
            return
        indices = self.image_gallery.selected_indices()
        if len(indices) != 1:
            return
        was_skipped = draft.is_auto_skipped()
        new_row = draft.move_image(indices[0], delta)
        if new_row != indices[0]:
            self.image_gallery.set_image_inputs(draft.images, select_row=new_row)
            self._update_image_controls()
            self._after_draft_edited(was_skipped)

    def _restore_removed_images(self):
        draft = self._current_draft
        if draft is None or not draft.removed_images:
            return
        was_skipped = draft.is_auto_skipped()
        draft.restore_removed_images()
        self.image_gallery.set_image_inputs(draft.images)
        self._update_image_controls()
        self._after_draft_edited(was_skipped)

    def _reset_current_note(self):
        draft = self._current_draft
        if draft is None:
            return
        draft.reset_all()
        self._show_draft(draft)
        self._sync_current_list_item()
        self._refresh_summary()

    def _step_list(self, delta: int):
        row = self.note_list.currentRow()
        target = row + delta
        if 0 <= target < self.note_list.count():
            self.note_list.setCurrentRow(target)

    def _skip_and_next(self):
        draft = self._current_draft
        if draft is None:
            return
        draft.selected = False
        self._sync_current_list_item()
        self._refresh_summary()
        row = self.note_list.currentRow()
        if row + 1 < self.note_list.count():
            self.note_list.setCurrentRow(row + 1)
        else:
            self._refresh_right_meta()

    def _update_nav_buttons(self):
        row = self.note_list.currentRow()
        count = self.note_list.count()
        has_draft = self._current_draft is not None
        self.prev_button.setEnabled(has_draft and row > 0)
        self.next_button.setEnabled(has_draft and 0 <= row < count - 1)
        self.skip_next_button.setEnabled(has_draft)
        self.reset_note_button.setEnabled(
            has_draft and (self._current_draft.is_modified or self._current_draft.selected != self._current_draft.orig_selected)
        )

    def _update_image_controls(self):
        draft = self._current_draft
        if draft is None:
            for btn in (
                self.remove_image_button,
                self.move_left_button,
                self.move_right_button,
                self.restore_images_button,
            ):
                btn.setEnabled(False)
            self.restore_images_button.setText('恢复已移除')
            return
        selected = self.image_gallery.selected_indices()
        self.remove_image_button.setEnabled(bool(selected))
        self.move_left_button.setEnabled(len(selected) == 1 and selected[0] > 0)
        self.move_right_button.setEnabled(len(selected) == 1 and selected[0] + 1 < len(draft.images))
        removed_count = len(draft.removed_images)
        self.restore_images_button.setEnabled(removed_count > 0)
        self.restore_images_button.setText(f'恢复已移除（{removed_count}）' if removed_count else '恢复已移除')

    def _refresh_summary(self):
        total = len(self.drafts)
        pending = sum(1 for d in self.drafts if not d.is_auto_skipped())
        selected = self.selected_count()
        dup_skip = sum(1 for d in self.drafts if d.is_duplicate())
        excl_skip = sum(1 for d in self.drafts if d.is_excluded_skip())
        modified = self.modified_count()
        parts = [f'共 {total} 篇', f'待筛选 {pending} 篇', f'已选 {selected} 篇']
        if dup_skip:
            parts.append(f'重复跳过 {dup_skip} 篇')
        if excl_skip:
            parts.append(f'曾剔除跳过 {excl_skip} 篇')
        if modified:
            parts.append(f'已修改 {modified} 篇')
        self.stats_label.setText(' · '.join(parts))
        self.state_changed.emit()
