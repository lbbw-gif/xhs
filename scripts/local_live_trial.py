"""Standalone trial for offline Android Motion Photo batch generation."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import SimpleQueue
import sys
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QProgressBar, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from xhs_assistant.android_motion import (
    BatchOptions, FORMATS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, generate_batch,
)
from xhs_assistant.android_photo_metadata import _read, load_camera_presets
from xhs_assistant.local_live import MOTIONS


def bundled_ffmpeg():
    if getattr(sys, "frozen", False):
        root = Path(sys._MEIPASS)
    else:
        root = Path(__file__).resolve().parents[1] / "build" / "ffmpeg-9.0.2"
    return root / "media-tools" / "ffmpeg.exe"


def bundled_exiftool():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "exiftool" / "exiftool.exe"
    return (Path(__file__).resolve().parents[1] / "build" / "exiftool-13.63"
            / "package" / "bin" / "exiftool.exe")


def camera_presets_path():
    folder = (Path(sys._MEIPASS) / "presets" if getattr(sys, "frozen", False)
              else Path(__file__).resolve().parent)
    return folder / "xiaomi_17_pro_camera_presets.json"


class LiveTrial(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("安卓实况图批量生成 · 独立试用")
        self.resize(800, 770)
        self.ffmpeg = bundled_ffmpeg()
        self.exiftool = bundled_exiftool()
        self.future = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.events = SimpleQueue()
        self.stop_event = Event()
        self.folder = None
        self.sources = []
        self.output = None
        self.destination = None
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)

        layout = QVBoxLayout(self)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("生成模式"))
        self.mode = QComboBox()
        for caption, mode in (("图片生成", "image"), ("视频生成", "video")):
            self.mode.addItem(caption, mode)
        mode_row.addWidget(self.mode, 1)
        layout.addLayout(mode_row)

        source_row = QHBoxLayout()
        self.choose = QPushButton("选择文件")
        self.choose.clicked.connect(self.choose_files)
        self.choose_folder = QPushButton("选择素材文件夹")
        self.choose_folder.clicked.connect(self.choose_source_folder)
        self.recursive = QCheckBox("包含子文件夹")
        self.recursive.toggled.connect(self.scan_folder)
        self.clear = QPushButton("清空")
        self.clear.clicked.connect(self.clear_sources)
        for control in (self.choose, self.choose_folder, self.recursive, self.clear):
            source_row.addWidget(control)
        layout.addLayout(source_row)
        self.files = QListWidget()
        self.files.setMinimumHeight(100)
        layout.addWidget(self.files, 1)
        self.source_count = QLabel("待生成 0 个素材")
        layout.addWidget(self.source_count)

        settings = QFormLayout()
        self.duration = QSpinBox(minimum=1, maximum=15, value=3, suffix=" 秒")
        settings.addRow("片段时长", self.duration)
        self.motion = QComboBox()
        self.motion.addItem("不抖动", None)
        for motion in MOTIONS:
            self.motion.addItem(motion, motion)
        self.motion.setCurrentIndex(1)
        settings.addRow("图片动效", self.motion)
        self.keep_audio = QCheckBox("保留原视频声音")
        settings.addRow("声音", self.keep_audio)

        dimension_row = QHBoxLayout()
        self.resize_output = QCheckBox("自定义尺寸")
        self.width_spin = QSpinBox(minimum=320, maximum=3840, value=1080, singleStep=2)
        self.height_spin = QSpinBox(minimum=320, maximum=3840, value=1440, singleStep=2)
        self.fit = QComboBox()
        self.fit.addItem("居中裁切", "crop")
        self.fit.addItem("完整画面＋模糊填充", "blur")
        for control in (self.resize_output, self.width_spin, QLabel("×"), self.height_spin, self.fit):
            dimension_row.addWidget(control)
        self.resize_output.toggled.connect(self.refresh_controls)
        settings.addRow("输出尺寸", dimension_row)
        self.naming = QComboBox()
        self.naming.addItems(("保留源文件名", "时间＋随机编号"))
        settings.addRow("命名", self.naming)
        self.preserve_metadata = QCheckBox("保留来源、版权和已有拍摄参数")
        self.preserve_metadata.setChecked(True)
        settings.addRow("照片元数据", self.preserve_metadata)
        self.apply_camera_presets = QCheckBox("套用 Xiaomi 17 Pro 实拍参数（20 组）")
        settings.addRow("拍摄参数预设", self.apply_camera_presets)
        metadata_row = QHBoxLayout()
        self.artist = QLineEdit(placeholderText="作者（可选）", maxLength=120)
        self.copyright_text = QLineEdit(placeholderText="版权（可选）", maxLength=180)
        metadata_row.addWidget(self.artist)
        metadata_row.addWidget(self.copyright_text)
        settings.addRow("写入成品", metadata_row)
        layout.addLayout(settings)

        formats = QGroupBox("安卓输出格式（可多选）")
        format_grid = QGridLayout(formats)
        self.formats = {}
        for index, (key, label) in enumerate(FORMATS.items()):
            choice = QCheckBox(label)
            choice.setChecked(key == "universal")
            choice.toggled.connect(self.refresh_controls)
            self.formats[key] = choice
            format_grid.addWidget(choice, index // 3, index % 3)
        layout.addWidget(formats)

        destination_row = QHBoxLayout()
        self.output_label = QLabel("未选择导出目录")
        self.output_label.setTextFormat(Qt.PlainText)
        self.output_label.setWordWrap(True)
        destination_row.addWidget(self.output_label, 1)
        self.choose_output = QPushButton("选择导出目录")
        self.choose_output.clicked.connect(self.choose_destination)
        destination_row.addWidget(self.choose_output)
        layout.addLayout(destination_row)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel("选择图片或视频，按目标手机勾选输出格式。")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.generate = QPushButton("开始生成")
        self.generate.clicked.connect(self.start_batch)
        self.stop = QPushButton("停止")
        self.stop.clicked.connect(self.stop_batch)
        self.open_folder = QPushButton("打开导出目录")
        self.open_folder.clicked.connect(self.open_output)
        for control in (self.generate, self.stop, self.open_folder):
            controls.addWidget(control)
        layout.addLayout(controls)
        self.inputs = (
            self.mode, self.choose, self.choose_folder, self.recursive, self.clear,
            self.duration, self.resize_output, self.naming, self.choose_output, formats,
            self.preserve_metadata, self.apply_camera_presets, self.artist, self.copyright_text,
        )
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.refresh_controls()

    def refresh_controls(self):
        idle = self.future is None
        image_mode = self.mode.currentData() == "image"
        for control in self.inputs:
            control.setEnabled(idle)
        for control in (self.width_spin, self.height_spin, self.fit):
            control.setEnabled(idle and self.resize_output.isChecked())
        self.motion.setEnabled(idle and image_mode)
        self.keep_audio.setEnabled(idle and not image_mode)
        self.generate.setEnabled(idle and bool(self.sources) and any(c.isChecked() for c in self.formats.values()))
        self.stop.setEnabled(not idle and not self.stop_event.is_set())
        self.open_folder.setEnabled(idle and self.output is not None)

    def extensions(self):
        return IMAGE_EXTENSIONS if self.mode.currentData() == "image" else VIDEO_EXTENSIONS

    def change_mode(self):
        if self.folder is not None:
            self.scan_folder()
        else:
            self.set_sources([(path, rel) for path, rel in self.sources
                              if path.suffix.lower() in self.extensions()])

    def choose_files(self):
        patterns = " ".join(f"*{ext}" for ext in sorted(self.extensions()))
        names, _ = QFileDialog.getOpenFileNames(self, "选择素材", "", f"素材 ({patterns})")
        if names:
            current = [] if self.folder is not None else self.sources
            self.folder = None
            files = dict.fromkeys([*current, *((Path(name), Path()) for name in names)])
            self.set_sources(list(files))

    def choose_source_folder(self):
        selected = QFileDialog.getExistingDirectory(self, "选择素材文件夹", str(self.folder or ""))
        if selected:
            self.folder = Path(selected)
            self.scan_folder()

    def scan_folder(self):
        if self.folder is None:
            return
        pattern = "**/*" if self.recursive.isChecked() else "*"
        sources = []
        for path in self.folder.glob(pattern):
            relative = path.relative_to(self.folder)
            if (path.is_file() and path.suffix.lower() in self.extensions()
                    and not any(part.startswith("安卓实况_") for part in relative.parts[:-1])):
                sources.append((path, relative.parent))
        self.set_sources(sorted(sources, key=lambda item: str(item[0]).casefold()))

    def set_sources(self, sources):
        self.sources = sources
        self.files.clear()
        self.files.addItems([str(relative / path.name) for path, relative in sources])
        self.source_count.setText(f"待生成 {len(sources)} 个素材")
        self.refresh_controls()

    def clear_sources(self):
        self.folder = None
        self.set_sources([])

    def choose_destination(self):
        initial = self.destination or self.folder or (self.sources[0][0].parent if self.sources else "")
        selected = QFileDialog.getExistingDirectory(self, "选择导出目录", str(initial))
        if selected:
            self.destination = Path(selected)
            self.output_label.setText(str(self.destination))

    def start_batch(self):
        if self.future is not None or not self.sources:
            return
        if not self.ffmpeg.is_file() or not self.exiftool.is_file():
            self.status.setText("程序目录缺少内置媒体组件，请重新获取完整程序目录。")
            return
        if self.destination is None:
            self.choose_destination()
        if self.destination is None:
            return
        size = None
        if self.resize_output.isChecked():
            size = (self.width_spin.value(), self.height_spin.value())
            if any(value % 2 for value in size):
                self.status.setText("自定义宽高须为偶数。")
                return
        try:
            presets = load_camera_presets(camera_presets_path()) if self.apply_camera_presets.isChecked() else ()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status.setText(f"无法读取拍摄预设：{exc}")
            return
        options = BatchOptions(
            self.mode.currentData(), self.duration.value(), self.motion.currentData(),
            tuple(key for key, choice in self.formats.items() if choice.isChecked()),
            self.keep_audio.isChecked(), size, self.fit.currentData(), self.naming.currentIndex() == 1,
            self.preserve_metadata.isChecked(), self.artist.text().strip(), self.copyright_text.text().strip(),
            camera_presets=presets,
        )
        self.stop_event.clear()
        self.output = None
        self.progress.setRange(0, len(self.sources))
        self.progress.setValue(0)
        self.status.setText("正在准备素材…")
        self.future = self.pool.submit(
            generate_batch, tuple(self.sources), self.destination, options, self.ffmpeg,
            self.stop_event, lambda *update: self.events.put(update),
            exiftool=self.exiftool,
        )
        self.refresh_controls()
        self.timer.start()

    def stop_batch(self):
        self.stop_event.set()
        self.status.setText("正在停止，已生成的文件会保留。")
        self.refresh_controls()

    def poll(self):
        while not self.events.empty():
            number, total, name = self.events.get_nowait()
            if not self.stop_event.is_set():
                self.progress.setValue(number - 1)
                self.status.setText(f"素材 {number}/{total} · {name}")
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        try:
            root, completed, errors, stopped = self.future.result()
            self.output = root
            result = "已停止" if stopped else "已完成"
            self.status.setText(f"{result} · 导出 {completed} 个片段 · {len(errors)} 个素材失败")
            if errors:
                self.status.setText(self.status.text() + f"\n首个失败：{errors[0]}")
                (root / "失败记录.txt").write_text("\n".join(errors), encoding="utf-8")
            if not stopped:
                self.progress.setValue(self.progress.maximum())
        except Exception as exc:
            self.status.setText(f"生成失败：{exc}")
        finally:
            self.future = None
            self.refresh_controls()

    def open_output(self):
        if self.output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output)))

    def closeEvent(self, event):
        if self.future is not None:
            self.stop_batch()
            event.ignore()
            return
        self.pool.shutdown(wait=False)
        super().closeEvent(event)


def self_test(window, receipt):
    if not window.isVisible():
        raise RuntimeError("试用窗口未启动")
    with TemporaryDirectory(prefix="android-live-trial-") as temporary:
        root = Path(temporary)
        source = root / "sample.png"
        image = QImage(320, 400, QImage.Format_RGB32)
        image.fill(0xFF3A6488)
        if not image.save(str(source)):
            raise RuntimeError("无法创建自检样图")
        presets = load_camera_presets(camera_presets_path())
        if len(presets) != 20:
            raise RuntimeError("预设组数不正确")
        output, completed, errors, stopped = generate_batch(
            [(source, Path())], root,
            BatchOptions("image", 3, "缓慢放大", tuple(FORMATS), artist="测试作者", camera_presets=presets),
            window.ffmpeg, Event(), lambda *_: None, exiftool=window.exiftool,
        )
        photos = list(output.rglob("*.jpg"))
        if errors or stopped or completed != 1 or len(photos) != 7 or len(list(output.rglob("*.mp4"))) != 1:
            raise RuntimeError(f"七种安卓实况导出校验失败：{errors}")
        if any(path.stat().st_size == 0 for path in photos):
            raise RuntimeError("实况文件为空")
        for photo in photos:
            tags = _read(window.exiftool, root, str(photo), (
                "-EXIF:Model", "-EXIF:ISO", "-EXIF:ImageUniqueID", "-XMP:ModifyDate",
            ))
            if tags.get("Model") != "Xiaomi 17 Pro" or any(
                tag not in tags for tag in ("ISO", "ImageUniqueID", "ModifyDate")
            ):
                raise RuntimeError("成品拍摄预设或时间字段回读失败")
    receipt.write_text(f"OK\n{window.ffmpeg}\n{window.exiftool}\n", encoding="utf-8")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = LiveTrial()
    window.show()
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        app.processEvents()
        receipt = Path(sys.argv[2])
        try:
            self_test(window, receipt)
        except Exception as exc:
            receipt.write_text(f"FAILED\n{exc}\n", encoding="utf-8")
            sys.exit(1)
        window.close()
        sys.exit(0)
    sys.exit(app.exec())
