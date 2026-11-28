#!/usr/bin/env python3
"""Heartview: browse a folder of photos and videos, heart them, sort them."""

import os
import re
import shutil
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PyQt6.QtCore import (
    QFileSystemWatcher, QObject, QPointF, QRect, QSettings, QSize, Qt, QTimer,
    QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QColor, QIcon, QKeySequence, QMovie, QPainter, QPainterPath,
    QPalette, QPixmap, QPolygonF,
)
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGraphicsPixmapItem,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QListView, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressDialog,
    QPushButton, QSlider, QStackedWidget, QStyle, QStyledItemDelegate,
    QToolButton, QVBoxLayout, QWidget,
)

import media
from store import HeartStore

HERE = os.path.dirname(os.path.realpath(__file__))
THUMB = 112
CACHE_BYTES = 600 * 1024 * 1024
HEART_RED = QColor("#ff3b5c")
SORTS = ["Name", "Date taken", "Date modified", "Size", "Type"]
PATH_ROLE = Qt.ItemDataRole.UserRole
HEART_ROLE = Qt.ItemDataRole.UserRole + 1


def natural_key(path):
    name = os.path.basename(path).casefold()
    return [(0, int(p), "") if p.isdigit() else (1, 0, p)
            for p in re.split(r"([0-9]+)", name) if p]


def display_text(text):
    """Make undecodable filename bytes safe to show."""
    return text.encode("utf-8", "replace").decode("utf-8")


def free_name(folder, name):
    stem, suffix = os.path.splitext(name)
    candidate, n = os.path.join(folder, name), 2
    while os.path.lexists(candidate):
        candidate = os.path.join(folder, f"{stem} ({n}){suffix}")
        n += 1
    return candidate


def heart_path(x, y, size):
    path = QPainterPath(QPointF(x + size / 2, y + size * 0.92))
    path.cubicTo(x - size * 0.25, y + size * 0.45, x + size * 0.12, y - size * 0.12,
                 x + size / 2, y + size * 0.25)
    path.cubicTo(x + size * 0.88, y - size * 0.12, x + size * 1.25, y + size * 0.45,
                 x + size / 2, y + size * 0.92)
    return path


class Bridge(QObject):
    """Carries worker thread results back to the UI thread."""

    image = pyqtSignal(str, object)
    thumb = pyqtSignal(int, str, object)
    dates = pyqtSignal(int, object)
    progress = pyqtSignal(int)
    exported = pyqtSignal(object, object)


class ImageView(QGraphicsView):
    """Zoomable, pannable picture. Double click toggles fit and 100%."""

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self.item)
        self.fitted = True
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor("#0d0d0f"))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    def show_pixmap(self, pixmap, keep_zoom=False):
        self.item.setPixmap(pixmap)
        self.scene().setSceneRect(self.item.boundingRect())
        if not keep_zoom:
            self.fit()

    def fit(self):
        self.fitted = True
        self.resetTransform()
        rect = self.item.boundingRect()
        if rect.isEmpty():
            return
        scale = min(self.viewport().width() / rect.width(),
                    self.viewport().height() / rect.height(), 1.0)
        self.scale(scale, scale)
        self.centerOn(self.item)

    def zoom(self, factor):
        new = self.transform().m11() * factor
        if 0.02 < new < 40:
            self.fitted = False
            self.scale(factor, factor)

    def wheelEvent(self, event):
        self.zoom(1.0015 ** event.angleDelta().y())

    def mouseDoubleClickEvent(self, event):
        if self.fitted:
            point = self.mapToScene(event.position().toPoint())
            self.resetTransform()
            self.fitted = False
            self.centerOn(point)
        else:
            self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()


class SeekSlider(QSlider):
    """A slider that jumps to wherever it is clicked."""

    def mousePressEvent(self, event):
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), int(event.position().x()), self.width())
        self.setValue(value)
        self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class ThumbDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cell = option.rect.adjusted(3, 3, -3, -3)
        painter.fillRect(cell, QColor("#222227"))
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon is not None:
            icon.paint(painter, cell)
        else:
            painter.setPen(QColor("#888890"))
            painter.drawText(cell, Qt.AlignmentFlag.AlignCenter,
                             media.ext(index.data(PATH_ROLE)).upper())
        if media.is_video(index.data(PATH_ROLE)):
            x, y = cell.left() + 8, cell.bottom() - 20
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawEllipse(x - 3, y - 3, 20, 20)
            painter.setBrush(QColor("white"))
            painter.drawPolygon(QPolygonF(
                [QPointF(x + 3, y + 2), QPointF(x + 12, y + 7), QPointF(x + 3, y + 12)]))
        if index.data(HEART_ROLE):
            painter.setPen(QColor("white"))
            painter.setBrush(HEART_RED)
            painter.drawPath(heart_path(cell.right() - 24, cell.top() + 5, 19))
        if option.state & QStyle.StateFlag.State_Selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = painter.pen()
            pen.setColor(QColor("white"))
            pen.setWidth(3)
            painter.setPen(pen)
            painter.drawRect(QRect(cell))
        painter.restore()


class MainWindow(QMainWindow):
    def __init__(self, store=None):
        super().__init__()
        self.store = store or HeartStore()
        self.settings = QSettings("heartview", "heartview")
        self.bridge = Bridge()
        self.loader = ThreadPoolExecutor(max_workers=2)
        self.thumber = ThreadPoolExecutor(max_workers=4)
        self.worker = ThreadPoolExecutor(max_workers=1)

        self.folder = None
        self.all_files = []
        self.files = []          # what is shown, in order
        self.index = -1
        self.hearts = set()
        self.generation = 0      # bumps on folder change to drop stale results
        self.cache = OrderedDict()
        self.loading = {}
        self.thumbs = {}
        self.thumb_jobs = {}
        self.items = {}
        self.dates = {}
        self.dates_pending = False
        self.shown_path = None
        self.movie = None

        self.bridge.image.connect(self.on_image)
        self.bridge.thumb.connect(self.on_thumb)
        self.bridge.dates.connect(self.on_dates)

        self.watcher = QFileSystemWatcher(self)
        self.rescan_timer = QTimer(self, singleShot=True, interval=700)
        self.rescan_timer.timeout.connect(self.rescan)
        self.watcher.directoryChanged.connect(lambda _: self.rescan_timer.start())
        self.thumb_timer = QTimer(self, singleShot=True, interval=60)
        self.thumb_timer.timeout.connect(self.request_thumbs)

        self.setWindowTitle("Heartview")
        self.setWindowIcon(QIcon(os.path.join(HERE, "icon.svg")))
        self.build_ui()
        self.build_actions()
        self.resize(1400, 900)
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.update_info()

    # ---------------------------------------------------------------- layout

    def button(self, text, slot, tip=None, checkable=False):
        button = QToolButton()
        button.setText(text)
        button.setCheckable(checkable)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tip:
            button.setToolTip(tip)
        button.clicked.connect(slot)
        return button

    def build_ui(self):
        root = QWidget()
        column = QVBoxLayout(root)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.top = QWidget()
        top = QHBoxLayout(self.top)
        top.setContentsMargins(8, 6, 8, 6)
        top.addWidget(self.button("Open", self.choose_file, "Ctrl+O"))
        top.addSpacing(16)
        self.sort_box = QComboBox()
        self.sort_box.addItems(SORTS)
        self.sort_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        saved = self.settings.value("sort", SORTS[0])
        self.sort_box.setCurrentText(saved if saved in SORTS else SORTS[0])
        self.sort_box.activated.connect(self.apply_view)
        top.addWidget(self.sort_box)
        self.reverse_button = self.button("↑", self.apply_view, "Sort direction", True)
        self.reverse_button.setChecked(self.settings.value("reverse", False, bool))
        top.addWidget(self.reverse_button)
        self.first_button = self.button("♥ first", self.apply_view, None, True)
        self.first_button.setChecked(self.settings.value("hearts_first", False, bool))
        top.addWidget(self.first_button)
        self.only_button = self.button("Only ♥", self.apply_view, "G", True)
        top.addWidget(self.only_button)
        top.addStretch()

        export = self.button("Export ♥", lambda: None)
        menu = QMenu(export)
        menu.addAction("Copy hearted to…", lambda: self.choose_export(move=False))
        menu.addAction("Move hearted to…", lambda: self.choose_export(move=True))
        export.setMenu(menu)
        export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_button = export
        top.addWidget(export)
        top.addWidget(self.button("⛶", self.toggle_fullscreen, "Fullscreen (F)"))
        column.addWidget(self.top)

        self.stage = QStackedWidget()
        empty = QWidget()
        box = QVBoxLayout(empty)
        open_big = QPushButton("Open")
        open_big.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        open_big.setFixedSize(160, 48)
        open_big.clicked.connect(self.choose_file)
        box.addWidget(open_big, alignment=Qt.AlignmentFlag.AlignCenter)
        self.view = ImageView()
        self.message = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)

        video_page = QWidget()
        video_box = QVBoxLayout(video_page)
        video_box.setContentsMargins(0, 0, 0, 0)
        video_box.setSpacing(0)
        self.video = QVideoWidget()
        self.video.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        video_box.addWidget(self.video, 1)
        controls = QHBoxLayout()
        controls.setContentsMargins(8, 4, 8, 4)
        self.play_button = self.button("⏸", self.toggle_play, "Space")
        self.seek_slider = SeekSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.time_label = QLabel("0:00 / 0:00")
        self.mute_button = self.button("🔊", self.toggle_mute, "M")
        for widget in (self.play_button, self.seek_slider, self.time_label,
                       self.mute_button):
            controls.addWidget(widget)
        video_box.addLayout(controls)

        for page in (empty, self.view, video_page, self.message):
            self.stage.addWidget(page)
        self.empty_page, self.video_page = empty, video_page
        column.addWidget(self.stage, 1)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setMuted(self.settings.value("muted", False, bool))
        self.mute_button.setText("🔇" if self.audio.isMuted() else "🔊")
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self.on_position)
        self.player.durationChanged.connect(
            lambda d: self.seek_slider.setRange(0, int(d)))
        self.player.playbackStateChanged.connect(
            lambda s: self.play_button.setText(
                "⏸" if s == QMediaPlayer.PlaybackState.PlayingState else "▶"))
        self.player.errorOccurred.connect(self.on_player_error)
        self.seek_slider.sliderMoved.connect(self.player.setPosition)

        self.bottom = QWidget()
        bottom = QHBoxLayout(self.bottom)
        bottom.setContentsMargins(12, 2, 12, 2)
        self.name_label = QLabel()
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setMinimumWidth(1)
        self.count_label = QLabel(alignment=Qt.AlignmentFlag.AlignRight
                                  | Qt.AlignmentFlag.AlignVCenter)
        self.heart_button = self.button("♡", self.toggle_heart, "H")
        self.heart_button.setObjectName("heart")
        bottom.addWidget(self.name_label, 1)
        bottom.addWidget(self.heart_button)
        bottom.addWidget(self.count_label, 1)
        column.addWidget(self.bottom)

        self.strip = QListWidget()
        self.strip.setFlow(QListView.Flow.LeftToRight)
        self.strip.setWrapping(False)
        self.strip.setUniformItemSizes(True)
        self.strip.setIconSize(QSize(THUMB, THUMB))
        self.strip.setItemDelegate(ThumbDelegate(self.strip))
        self.strip.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.strip.setFixedHeight(THUMB + 24)
        self.strip.itemClicked.connect(
            lambda item: self.show_index(self.strip.row(item)))
        self.strip.horizontalScrollBar().valueChanged.connect(
            lambda _: self.thumb_timer.start())
        column.addWidget(self.strip)
        self.setCentralWidget(root)
        self.setAcceptDrops(True)

    def build_actions(self):
        def action(keys, slot):
            a = QAction(self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.triggered.connect(lambda _=False: slot())
            self.addAction(a)

        action(["Right", "PgDown"], lambda: self.step(1))
        action(["Left", "PgUp"], lambda: self.step(-1))
        action(["Home"], lambda: self.show_index(0))
        action(["End"], lambda: self.show_index(len(self.files) - 1))
        action(["H", "Up"], self.toggle_heart)
        action(["G"], self.only_button.click)
        action(["F", "F11"], self.toggle_fullscreen)
        action(["Esc"], self.leave_fullscreen)
        action(["Space"], self.toggle_play)
        action(["M"], self.toggle_mute)
        action(["Shift+Right"], lambda: self.skip(5000))
        action(["Shift+Left"], lambda: self.skip(-5000))
        action(["+", "="], lambda: self.view.zoom(1.25))
        action(["-"], lambda: self.view.zoom(0.8))
        action(["0"], self.view.fit)
        action(["F5"], self.rescan)
        action(["Ctrl+O"], self.choose_file)
        action(["Ctrl+Q", "Ctrl+W"], self.close)

    # ---------------------------------------------------------------- folder

    def choose_file(self):
        start = self.folder or self.settings.value("folder", os.path.expanduser("~"))
        patterns = " ".join(f"*.{e} *.{e.upper()}" for e in sorted(media.SUPPORTED))
        path, _ = QFileDialog.getOpenFileName(
            self, "Open", start, f"Photos and videos ({patterns});;All files (*)")
        if path:
            self.open_path(path)

    def scan(self, folder):
        with os.scandir(folder) as entries:
            return [e.path for e in entries
                    if not e.name.startswith(".")
                    and media.is_supported(e.name) and e.is_file()]

    def open_path(self, path):
        path = os.path.abspath(path)
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        try:
            files = self.scan(folder)
        except OSError as error:
            QMessageBox.warning(self, "Heartview", str(error))
            return
        target = None if os.path.isdir(path) else path
        if target and target not in files and os.path.isfile(target):
            files.append(target)  # explicitly opened hidden or oddly named file

        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.watcher.addPath(folder)
        self.folder = folder
        self.settings.setValue("folder", folder)
        self.reset_jobs()
        self.thumbs.clear()
        self.cache.clear()
        self.dates.clear()
        self.all_files = files
        self.hearts = self.store.hearted_among(files)
        self.only_button.setChecked(False)
        self.files, self.index, self.shown_path = [], -1, None
        self.apply_view(select=target)

    def rescan(self):
        if not self.folder:
            return
        try:
            files = self.scan(self.folder)
        except OSError:
            files = []
        current = self.current()
        if current and current not in files and os.path.isfile(current):
            files.append(current)
        if set(files) == set(self.all_files):
            return
        self.all_files = files
        self.hearts = self.store.hearted_among(files)
        self.dates_pending = False
        self.apply_view()

    def reset_jobs(self):
        self.generation += 1
        for job in list(self.thumb_jobs.values()) + list(self.loading.values()):
            job.cancel()
        self.thumb_jobs.clear()
        self.loading.clear()
        self.dates_pending = False

    def sorted_files(self, files):
        mode = self.sort_box.currentText()

        def stat(path, field):
            try:
                return getattr(os.stat(path), field)
            except OSError:
                return 0

        keys = {
            "Name": lambda p: natural_key(p),
            "Date taken": lambda p: (self.dates.get(p) or stat(p, "st_mtime"),
                                     natural_key(p)),
            "Date modified": lambda p: (stat(p, "st_mtime"), natural_key(p)),
            "Size": lambda p: (stat(p, "st_size"), natural_key(p)),
            "Type": lambda p: (media.ext(p), natural_key(p)),
        }
        files = sorted(files, key=keys[mode], reverse=self.reverse_button.isChecked())
        if self.first_button.isChecked():
            files.sort(key=lambda p: p not in self.hearts)  # stable
        return files

    def request_dates(self):
        missing = [p for p in self.all_files if p not in self.dates]
        if not missing or self.dates_pending:
            return
        self.dates_pending = True
        generation = self.generation

        def work():
            found = {}
            try:
                found = media.capture_dates(missing)
            finally:
                self.bridge.dates.emit(generation, {p: found.get(p) for p in missing})

        self.worker.submit(work)

    def on_dates(self, generation, dates):
        if generation != self.generation:
            return
        self.dates_pending = False
        self.dates.update(dates)
        if self.sort_box.currentText() == "Date taken":
            self.apply_view()

    def apply_view(self, *_, select=None):
        """Re-filter and re-sort, staying on the same file where possible."""
        previous, old_index = select or self.current(), self.index
        self.reverse_button.setText("↓" if self.reverse_button.isChecked() else "↑")
        files = self.all_files
        if self.only_button.isChecked():
            files = [p for p in files if p in self.hearts]
        self.files = self.sorted_files(files)
        if self.sort_box.currentText() == "Date taken":
            self.request_dates()

        self.strip.clear()
        self.items = {}
        for path in self.files:
            item = QListWidgetItem()
            item.setData(PATH_ROLE, path)
            item.setData(HEART_ROLE, path in self.hearts)
            item.setSizeHint(QSize(THUMB + 6, THUMB + 6))
            item.setToolTip(display_text(os.path.basename(path)))
            if path in self.thumbs:
                item.setIcon(self.thumbs[path])
            self.strip.addItem(item)
            self.items[path] = item

        if previous in self.items:
            index = self.files.index(previous)
        elif previous:
            index = min(max(old_index, 0), len(self.files) - 1)
        else:
            index = 0 if self.files else -1
        self.show_index(index)

    # ---------------------------------------------------------------- display

    def current(self):
        return self.files[self.index] if 0 <= self.index < len(self.files) else None

    def step(self, delta):
        if self.files:
            self.show_index((self.index + delta) % len(self.files))

    def stop_media(self):
        if self.movie:
            self.movie.stop()
            self.movie = None
        if not self.player.source().isEmpty():
            self.player.stop()
            self.player.setSource(QUrl())

    def show_message(self, text):
        self.message.setText(display_text(text))
        self.stage.setCurrentWidget(self.message)

    def show_index(self, index):
        if not 0 <= index < len(self.files):
            self.index = -1
            self.stop_media()
            self.shown_path = None
            if not self.folder:
                self.stage.setCurrentWidget(self.empty_page)
            elif self.only_button.isChecked():
                self.show_message("No hearted files")
            else:
                self.show_message("No photos or videos")
            self.update_info()
            return
        self.index = index
        path = self.files[index]
        self.strip.setCurrentRow(index)
        self.strip.scrollToItem(self.strip.item(index),
                                QListView.ScrollHint.PositionAtCenter)
        self.thumb_timer.start()
        self.update_info()
        if path == self.shown_path:
            return
        self.stop_media()
        self.shown_path = path
        if media.is_video(path):
            self.stage.setCurrentWidget(self.video_page)
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
        elif media.is_animated(path):
            self.movie = QMovie(path)
            movie = self.movie
            first = [True]

            def frame(_):
                if movie is self.movie:
                    self.view.show_pixmap(movie.currentPixmap(), not first[0])
                    first[0] = False

            movie.frameChanged.connect(frame)
            self.stage.setCurrentWidget(self.view)
            movie.start()
        elif path in self.cache:
            self.cache.move_to_end(path)
            self.present(path, self.cache[path])
        else:
            self.view.show_pixmap(QPixmap())
            self.stage.setCurrentWidget(self.view)
            self.load(path)
        self.prefetch()

    def present(self, path, result):
        if isinstance(result, str):
            self.show_message(f"Can't open {os.path.basename(path)}\n{result}")
        else:
            self.view.show_pixmap(QPixmap.fromImage(result))
            self.stage.setCurrentWidget(self.view)
        self.update_info()

    def prefetch(self):
        wanted = [self.files[(self.index + d) % len(self.files)] for d in (0, 1, -1, 2)]
        for path, job in list(self.loading.items()):
            if path not in wanted and job.cancel():
                del self.loading[path]
        for path in wanted:
            if not media.is_video(path) and path not in self.cache:
                self.load(path)

    def load(self, path):
        if path in self.loading:
            return

        def work():
            try:
                result = media.load_image(path)
            except Exception as error:
                result = str(error) or type(error).__name__
            self.bridge.image.emit(path, result)

        self.loading[path] = self.loader.submit(work)

    def on_image(self, path, result):
        self.loading.pop(path, None)
        if path not in self.items:
            return
        self.cache[path] = result

        def weight(value):
            return 0 if isinstance(value, str) else value.sizeInBytes()

        while len(self.cache) > 1 and sum(map(weight, self.cache.values())) > CACHE_BYTES:
            self.cache.popitem(last=False)
        if path == self.current() and not media.is_animated(path):
            self.present(path, result)

    def request_thumbs(self):
        if not self.files:
            return
        width = self.strip.viewport().width()
        first = self.strip.indexAt(self.strip.viewport().rect().center()).row()
        first = self.index if first < 0 else first
        reach = width // (THUMB + 6) + 6
        wanted = {self.files[i] for i in range(max(0, first - reach),
                                               min(len(self.files), first + reach))}
        for path, job in list(self.thumb_jobs.items()):
            if path not in wanted and job.cancel():
                del self.thumb_jobs[path]
        for path in self.files:
            if path in wanted and path not in self.thumbs and path not in self.thumb_jobs:
                self.thumb_jobs[path] = self.thumber.submit(
                    self.make_thumb, self.generation, path)

    def make_thumb(self, generation, path):
        try:
            image = media.load_image(path, max_side=THUMB * 2)
        except Exception:
            image = None
        self.bridge.thumb.emit(generation, path, image)

    def on_thumb(self, generation, path, image):
        if generation != self.generation:
            return
        self.thumb_jobs.pop(path, None)
        icon = QIcon() if image is None else QIcon(QPixmap.fromImage(image))
        if image is None:
            return  # leave the file type label in place
        self.thumbs[path] = icon
        if path in self.items:
            self.items[path].setIcon(icon)

    def update_info(self):
        path = self.current()
        self.heart_button.setEnabled(bool(path))
        self.export_button.setEnabled(bool(self.hearts))
        hearted = path in self.hearts
        self.heart_button.setText("♥" if hearted else "♡")
        self.heart_button.setProperty("on", hearted)
        self.heart_button.style().unpolish(self.heart_button)
        self.heart_button.style().polish(self.heart_button)
        if not path:
            self.name_label.setText("")
            self.count_label.setText("")
            self.setWindowTitle("Heartview")
            return
        name = display_text(os.path.basename(path))
        self.setWindowTitle(f"{name} - Heartview")
        details = [name]
        result = self.cache.get(path)
        if result is not None and not isinstance(result, str):
            details.append(f"{result.width()} × {result.height()}")
        try:
            info = os.stat(path)
            when = datetime.fromtimestamp(self.dates.get(path) or info.st_mtime)
            details.append(f"{info.st_size / 1e6:.1f} MB")
            details.append(when.strftime("%b %-d, %Y  %-I:%M %p"))
        except (OSError, ValueError):
            pass
        self.name_label.setText("    ".join(details))
        self.count_label.setText(
            f"♥ {len(self.hearts)}    {self.index + 1} / {len(self.files)}")

    # ---------------------------------------------------------------- actions

    def toggle_heart(self):
        path = self.current()
        if not path:
            return
        hearted = path not in self.hearts
        try:
            self.store.set(path, hearted)
        except Exception as error:
            QMessageBox.warning(self, "Heartview", f"Couldn't save heart:\n{error}")
            return
        (self.hearts.add if hearted else self.hearts.discard)(path)
        if self.only_button.isChecked() and not hearted:
            self.apply_view()
        else:
            self.items[path].setData(HEART_ROLE, hearted)
            self.update_info()

    def toggle_play(self):
        if self.stage.currentWidget() is not self.video_page:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                self.player.setPosition(0)
            self.player.play()

    def skip(self, ms):
        if self.stage.currentWidget() is self.video_page:
            target = max(0, min(self.player.duration(), self.player.position() + ms))
            self.player.setPosition(target)

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.mute_button.setText("🔇" if self.audio.isMuted() else "🔊")
        self.settings.setValue("muted", self.audio.isMuted())

    def on_position(self, position):
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(int(position))

        def clock(ms):
            minutes, seconds = divmod(int(ms // 1000), 60)
            hours, minutes = divmod(minutes, 60)
            if hours:
                return f"{hours}:{minutes:02}:{seconds:02}"
            return f"{minutes}:{seconds:02}"

        self.time_label.setText(f"{clock(position)} / {clock(self.player.duration())}")

    def on_player_error(self, error, text):
        if error != QMediaPlayer.Error.NoError and self.current():
            self.show_message(f"Can't play {os.path.basename(self.current())}\n{text}")
            self.shown_path = None

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.leave_fullscreen()
        else:
            self.was_maximized = self.isMaximized()
            self.top.hide()
            self.strip.hide()
            self.showFullScreen()

    def leave_fullscreen(self):
        if not self.isFullScreen():
            return
        self.top.show()
        self.strip.show()
        self.showMaximized() if self.was_maximized else self.showNormal()
        self.thumb_timer.start()

    def choose_export(self, move):
        verb = "Move" if move else "Copy"
        folder = QFileDialog.getExistingDirectory(self, f"{verb} hearted to", self.folder)
        if not folder:
            return
        if os.path.realpath(folder) == os.path.realpath(self.folder):
            QMessageBox.information(self, "Heartview", "Choose a different folder.")
            return
        count = len(self.hearts)
        if move and QMessageBox.question(
                self, "Move hearted",
                f"Move {count} hearted file{'s' * (count != 1)} to\n{folder}?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.export(folder, move)

    def export(self, folder, move):
        sources = [p for p in self.sorted_files(self.all_files) if p in self.hearts]
        if move:
            self.stop_media()
            self.shown_path = None
        dialog = QProgressDialog(
            "Moving…" if move else "Copying…", "", 0, len(sources), self)
        dialog.setCancelButton(None)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(300)
        self.bridge.progress.connect(dialog.setValue)

        def work():
            done, errors = [], []
            for number, source in enumerate(sources, 1):
                try:
                    target = free_name(folder, os.path.basename(source))
                    (shutil.move if move else shutil.copy2)(source, target)
                    done.append((source, target))
                except OSError as error:
                    errors.append(f"{os.path.basename(source)}: {error.strerror or error}")
                self.bridge.progress.emit(number)
            self.bridge.exported.emit(done, errors)

        def finished(done, errors):
            self.bridge.exported.disconnect()
            self.bridge.progress.disconnect()
            dialog.close()
            for source, target in done:  # hearts follow the files
                self.store.set(target, True)
                if move and not os.path.exists(source):
                    self.store.forget(source)
            if errors:
                QMessageBox.warning(
                    self, "Heartview", display_text("\n".join(errors[:15])))
            if move:
                self.rescan()
                self.show_index(self.index)

        self.bridge.exported.connect(finished)
        self.worker.submit(work)

    # ---------------------------------------------------------------- events

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.open_path(url.toLocalFile())
                break

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.thumb_timer.start()

    def closeEvent(self, event):
        self.settings.setValue("sort", self.sort_box.currentText())
        self.settings.setValue("reverse", self.reverse_button.isChecked())
        self.settings.setValue("hearts_first", self.first_button.isChecked())
        if not self.isFullScreen():
            self.settings.setValue("geometry", self.saveGeometry())
        self.thumb_timer.stop()
        self.rescan_timer.stop()
        self.watcher.directoryChanged.disconnect()
        self.stop_media()
        self.reset_jobs()
        self.files = []
        for pool in (self.loader, self.thumber):
            pool.shutdown(wait=False, cancel_futures=True)
        self.worker.shutdown(wait=True)  # never abandon a half-finished export
        super().closeEvent(event)


def style(app):
    app.setStyle("Fusion")
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, colour in {
        roles.Window: "#17171a", roles.WindowText: "#e8e8ec",
        roles.Base: "#0d0d0f", roles.AlternateBase: "#1f1f23",
        roles.Text: "#e8e8ec", roles.Button: "#2a2a30",
        roles.ButtonText: "#e8e8ec", roles.Highlight: "#4a6cf7",
        roles.HighlightedText: "#ffffff", roles.ToolTipBase: "#2a2a30",
        roles.ToolTipText: "#e8e8ec",
    }.items():
        palette.setColor(role, QColor(colour))
    palette.setColor(QPalette.ColorGroup.Disabled, roles.ButtonText, QColor("#66666e"))
    app.setPalette(palette)
    app.setStyleSheet(
        "QToolButton { padding: 5px 12px; border: 1px solid #38383f; border-radius: 6px; }"
        "QToolButton:hover { background: #33333a; }"
        "QToolButton:checked { background: #4a6cf7; border-color: #4a6cf7; }"
        "QToolButton::menu-indicator { image: none; }"
        "QToolButton#heart { border: none; font-size: 30px; padding: 0 18px; }"
        f"QToolButton#heart[on=\"true\"] {{ color: {HEART_RED.name()}; }}"
        "QListWidget { border: none; }"
    )


def main():
    os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false")
    app = QApplication(sys.argv)
    app.setApplicationName("heartview")
    app.setDesktopFileName("heartview")
    style(app)
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        path = sys.argv[1]
        if path.startswith("file://"):
            path = QUrl(path).toLocalFile()
        QTimer.singleShot(0, lambda: window.open_path(path))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
