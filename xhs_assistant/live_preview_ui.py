"""Preview the actual still and embedded video from a Motion Photo."""

from pathlib import Path

from PySide6.QtCore import QSize, QSignalBlocker, QTemporaryDir, Qt, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout

from .android_motion import split_motion_photo
from .library_ui import Gallery
from .production_ui import ImagePreview


class LivePreview(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName('flowCard')
        self.signature = None
        self.playable = False
        self.clip = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.caption = QLabel('实况预览')
        self.caption.setObjectName('sectionHeading')
        toolbar.addWidget(self.caption, 1)
        self.play_button = QPushButton('播放实况')
        self.play_button.clicked.connect(self.toggle_playback)
        toolbar.addWidget(self.play_button)
        self.canvas = QStackedWidget()
        self.canvas.setStyleSheet('background:#f4f6f4; border-radius:8px;')
        self.still = ImagePreview()
        self.still.setAccessibleName('当前图片封面')
        self.video = QVideoWidget()
        self.video.setAspectRatioMode(Qt.KeepAspectRatio)
        self.canvas.addWidget(self.still)
        self.canvas.addWidget(self.video)
        layout.addWidget(self.canvas, 1)
        self.gallery = Gallery()
        self.gallery.setIconSize(QSize(62, 62))
        self.gallery.setObjectName('liveGallery')
        self.gallery.setStyleSheet('QListWidget#liveGallery::item { padding: 3px; }')
        self.gallery.setGridSize(QSize(104, 94))
        self.gallery.setFixedHeight(110)
        self.gallery.setWrapping(False)
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gallery.setAccessibleName('笔记图片顺序，第一张为封面')
        self.gallery.itemDoubleClicked.disconnect()
        self.gallery.itemDoubleClicked.connect(lambda _: self.toggle_playback())
        self.gallery.currentRowChanged.connect(self.select)
        layout.addWidget(self.gallery)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        self.video.videoSink().videoFrameChanged.connect(self.show_video)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.errorOccurred.connect(lambda *_: self.show_error(self.player.errorString()))
        self.select(-1)

    def refresh(self, note, paths, playable, revision=None):
        signature = (note, tuple(map(str, paths)), playable, revision)
        if signature == self.signature:
            return
        row = self.gallery.currentRow() if self.signature and self.signature[0] == note else 0
        self.signature = signature
        self.playable = playable
        self.still.display()
        with QSignalBlocker(self.gallery):
            self.gallery.set_images(paths)
            if paths:
                self.gallery.item(0).setText('1 · 封面')
                self.gallery.setCurrentRow(min(max(row, 0), len(paths) - 1))
        self.select(self.gallery.currentRow())

    def select(self, row):
        self.stop()
        item = self.gallery.item(row) if row >= 0 else None
        self.play_button.setEnabled(bool(item) and self.playable)
        self.still.display(item.data(Qt.UserRole) if item else None)
        if item:
            label = '实况封面' if self.playable else '待生成图片'
            self.caption.setText(f'{label} · 第 {row + 1} / {self.gallery.count()} 张')
        else:
            self.caption.setText('实况预览')

    def toggle_playback(self):
        if not self.play_button.isEnabled():
            return
        if self.clip:
            self.stop()
            return
        path = Path(self.gallery.currentItem().data(Qt.UserRole))
        try:
            _, video = split_motion_photo(path.read_bytes())
            self.clip = QTemporaryDir()
            if not self.clip.isValid():
                raise OSError('无法创建播放缓存。')
            movie = Path(self.clip.path()) / 'preview.mp4'
            movie.write_bytes(video)
        except (OSError, ValueError) as exc:
            self.show_error(str(exc))
            return
        self.error.hide()
        self.play_button.setText('停止播放')
        self.player.setSource(QUrl.fromLocalFile(str(movie)))
        self.player.play()

    def show_video(self, frame):
        if self.clip and frame.isValid() and self.canvas.currentWidget() != self.video:
            self.canvas.setCurrentWidget(self.video)

    def media_status(self, status):
        if status == QMediaPlayer.EndOfMedia:
            self.stop()

    def show_error(self, detail):
        self.stop()
        self.error.setText(f'实况播放失败。{detail}')
        self.error.show()

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())
        self.clip = None
        self.canvas.setCurrentWidget(self.still)
        self.play_button.setText('播放实况')
        self.error.hide()

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)
