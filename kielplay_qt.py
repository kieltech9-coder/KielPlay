# Copyright (C) 2026 KielTech
# SPDX-License-Identifier: GPL-2.0-or-later

import base64
import binascii
import ctypes
import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import subprocess
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import kielplay_services as services
from kielplay_taskbar import (
    TaskbarButtonCreatedEventFilter,
    WindowsTaskbarThumbnailToolbar,
)
from PySide6.QtCore import (
    QAbstractAnimation,
    QAbstractListModel,
    QEasingCurve,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QProcess,
    QPropertyAnimation,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QConicalGradient,
    QColor,
    QCursor,
    QDrag,
    QFont,
    QDesktopServices,
    QImage,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QPalette,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QSizePolicy,
    QSlider,
    QStyleOptionSlider,
    QStackedLayout,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


HOME_CATEGORIES = (
    "All",
    "Videos",
    "Movies",
    "Cartoons",
    "Music",
    "Games",
    "Nollywood",
    "Tech",
    "Education",
)
HOME_FEED_ENABLED = False
HOME_MIN_CARD_WIDTH = 296
HOME_CARD_HEIGHT = 316
SMOOTH_WHEEL_STEP_PIXELS = 36
HOME_PAGE_ERROR_RETRIES = 1
HOME_BATCH_SIZE = services.HOME_PAGE_SIZE
THUMBNAIL_CACHE_SIZE = 120
MUSIC_LIBRARY_RENDER_BATCH_SIZE = 50
STARTUP_ICON_DURATION_MS = 2500
AUDIO_EQUALIZER_BAND_COUNT = 10


class VlcVideoSurface(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.video_frame = QImage()
        self.zoom_to_fill = False

    def set_video_frame(self, frame):
        self.video_frame = frame
        self.update()

    def set_zoom_to_fill(self, enabled):
        self.zoom_to_fill = bool(enabled)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        bounds = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(bounds, 12, 12)
        painter.setClipPath(clip)
        painter.fillRect(bounds, Qt.GlobalColor.black)
        frame = self.video_frame
        if frame.isNull() or bounds.isEmpty():
            return

        frame_width = frame.width()
        frame_height = frame.height()
        if self.zoom_to_fill:
            scale = max(
                bounds.width() / frame_width,
                bounds.height() / frame_height,
            )
            source_width = bounds.width() / scale
            source_height = bounds.height() / scale
            source = QRectF(
                (frame_width - source_width) / 2,
                (frame_height - source_height) / 2,
                source_width,
                source_height,
            )
            target = bounds
        else:
            scale = min(
                bounds.width() / frame_width,
                bounds.height() / frame_height,
            )
            target_width = frame_width * scale
            target_height = frame_height * scale
            target = QRectF(
                bounds.x() + (bounds.width() - target_width) / 2,
                bounds.y() + (bounds.height() - target_height) / 2,
                target_width,
                target_height,
            )
            source = QRectF(frame.rect())
        painter.drawImage(target, frame, source)


class SelectionCheckBox(QCheckBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(24, 24)
        self.setTristate(False)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, _event):
        palette = self.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(
            QPen(palette.color(QPalette.ColorRole.WindowText), 2)
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 4, 4)
        if self.isChecked():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(
                QPen(
                    palette.color(QPalette.ColorRole.WindowText),
                    2.5,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            painter.drawLine(7, 12, 10, 15)
            painter.drawLine(10, 15, 17, 8)


class SpacebarPlaybackEventFilter(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, watched, event):
        if (
            not isinstance(event, QKeyEvent)
            or event.type() != QEvent.Type.KeyPress
            or event.key() != Qt.Key.Key_Space
            or event.isAutoRepeat()
            or not isinstance(watched, QWidget)
            or watched.window() is not self.window
        ):
            return False

        interactive_widgets = (
            QAbstractButton,
            QAbstractItemView,
            QComboBox,
            QLineEdit,
            QSlider,
        )
        focused = QApplication.focusWidget()
        if isinstance(focused, interactive_widgets) or isinstance(
            watched, interactive_widgets
        ):
            return False

        event.accept()
        self.window.toggle_playback()
        return True


class MusicTrackRowWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setProperty("trackHovered", False)

    def enterEvent(self, event):
        self.setProperty("trackHovered", True)
        self.update_selection_checkbox()
        super().enterEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.setProperty("trackHovered", False)
        self.update_selection_checkbox()

    def update_selection_checkbox(self):
        for object_name in (
            "musicTrackSelectionCheckbox",
            "playQueueSelectionCheckbox",
        ):
            checkbox = self.findChild(SelectionCheckBox, object_name)
            if checkbox is None:
                continue
            show_checkbox = (
                not checkbox.property("hideUntilRowHovered")
                or self.property("trackHovered")
                or checkbox.isChecked()
                or bool(self.property("playing"))
            )
            checkbox.setVisible(show_checkbox)


class MusicTrackPlayButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setProperty("activePlayGlyph", False)

    def set_active_playing(self, playing):
        self.setProperty("activePlayGlyph", bool(playing))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(
            QPen(
                QColor("#2B86BE" if self.isEnabled() else "#98A1AF"),
                1.8,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        center = QRectF(self.rect()).center()
        play_glyph = QPainterPath()
        play_glyph.moveTo(center.x() - 6, center.y() - 8)
        play_glyph.lineTo(center.x() + 6, center.y())
        play_glyph.lineTo(center.x() - 6, center.y() + 8)
        play_glyph.closeSubpath()
        painter.drawPath(play_glyph)
        painter.end()


class SeekSlider(QSlider):
    seekRequested = Signal()

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.pointer_seek_active = False

    def value_at_position(self, x):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        span = max(0, groove.width() - handle.width())
        if span == 0:
            return self.minimum()
        position = x - groove.x() - handle.width() // 2
        position = max(0, min(span, position))
        return QStyle.sliderValueFromPosition(
            self.minimum(),
            self.maximum(),
            position,
            span,
            option.upsideDown,
        )

    def mousePressEvent(self, event):
        if (
            self.isEnabled()
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.pointer_seek_active = True
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.setSliderDown(True)
            self.setValue(
                self.value_at_position(event.position().toPoint().x())
            )
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self.pointer_seek_active
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.setValue(
                self.value_at_position(event.position().toPoint().x())
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if (
            self.pointer_seek_active
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.setValue(
                self.value_at_position(event.position().toPoint().x())
            )
            self.pointer_seek_active = False
            self.setSliderDown(False)
            self.seekRequested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PlayerMainButton(QPushButton):
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.55)

        outer = self.rect().adjusted(3, 3, -3, -3)
        gradient = QConicalGradient(outer.center(), 0)
        gradient.setColorAt(0.0, QColor(services.BRAND_BLUE))
        gradient.setColorAt(0.42, QColor(services.BRAND_CYAN))
        gradient.setColorAt(0.72, QColor(services.BRAND_BLUE_HOVER))
        gradient.setColorAt(1.0, QColor(services.BRAND_BLUE))
        painter.setPen(QPen(gradient, 4))
        painter.setBrush(self.palette().color(QPalette.ColorRole.Button))
        painter.drawEllipse(outer)

        inner = outer.adjusted(3, 3, -3, -3)
        fill = self.palette().color(QPalette.ColorRole.Button)
        if self.underMouse():
            fill = fill.lighter(115)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(inner)

        icon_color = self.palette().color(QPalette.ColorRole.WindowText)
        painter.setPen(QPen(
            icon_color,
            2.2,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        ))
        painter.setBrush(icon_color)
        center = outer.center()
        if self.accessibleName() == "Pause":
            painter.drawRoundedRect(
                center.x() - 8,
                center.y() - 10,
                6,
                20,
                1.5,
                1.5,
            )
            painter.drawRoundedRect(
                center.x() + 2,
                center.y() - 10,
                6,
                20,
                1.5,
                1.5,
            )
        else:
            play_icon = QPainterPath()
            play_icon.moveTo(center.x() - 7, center.y() - 12)
            play_icon.lineTo(center.x() + 10, center.y())
            play_icon.lineTo(center.x() - 7, center.y() + 12)
            play_icon.closeSubpath()
            painter.drawPath(play_icon)
        painter.end()


class ConfirmationToast(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("confirmationToast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumWidth(220)
        self.setMaximumWidth(420)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 16, 10)
        self.message_label = QLabel()
        self.message_label.setObjectName("confirmationToastMessage")
        self.message_label.setWordWrap(True)
        self.message_label.setMaximumWidth(380)
        layout.addWidget(self.message_label)

        self.animation = QPropertyAnimation(self, b"pos", self)
        self.animation.setDuration(190)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.dismiss_timer = QTimer(self)
        self.dismiss_timer.setSingleShot(True)
        self.dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def set_theme_colors(self, colors):
        self.setStyleSheet(
            "QFrame#confirmationToast { "
            f"background: {colors['surface']}; "
            f"border: 1px solid {colors['border']}; "
            f"border-left: 3px solid {colors['accent']}; "
            "border-radius: 8px; }"
            "QLabel#confirmationToastMessage { "
            f"color: {colors['text']}; "
            "background: transparent; font-weight: 600; }"
        )

    def target_position(self):
        parent = self.parentWidget()
        bottom = parent.height() - 20
        player_bar = parent.findChild(QFrame, "playerBar")
        if player_bar is not None and player_bar.isVisible():
            bottom = min(bottom, player_bar.y() - 12)
        return QPoint(
            max(12, parent.width() - self.width() - 20),
            max(12, bottom - self.height()),
        )

    def show_message(self, message):
        parent = self.parentWidget()
        self.message_label.setText(message)
        self.adjustSize()
        target = self.target_position()
        if self.isHidden():
            self.move(parent.width(), target.y())
        self.show()
        self.raise_()
        self.animation.stop()
        self.animation.setStartValue(self.pos())
        self.animation.setEndValue(target)
        self.animation.start()
        self.dismiss_timer.start(3000)

    def reposition(self):
        if self.isHidden():
            return
        self.animation.stop()
        self.move(self.target_position())


class ElidedLabel(QLabel):
    def __init__(self, text, parent=None):
        self._full_text = str(text)
        super().__init__(self._full_text, parent)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.update_elided_text()

    def setText(self, text):
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self.update_elided_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_elided_text()

    def update_elided_text(self):
        displayed_text = self.fontMetrics().elidedText(
            self._full_text,
            Qt.TextElideMode.ElideRight,
            self.contentsRect().width(),
        )
        if QLabel.text(self) != displayed_text:
            super().setText(displayed_text)


class ClickableArtworkLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class ClickableElidedLabel(ElidedLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


def create_round_app_icon(size):
    source = QPixmap(str(Path(services.BASE_DIR) / "kielplay.jpg"))
    if source.isNull():
        source = QPixmap(str(Path(services.BASE_DIR) / "icon.ico"))
    if source.isNull():
        return QPixmap()

    image = source.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    circular = QPixmap(size, size)
    circular.fill(Qt.GlobalColor.transparent)
    painter = QPainter(circular)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    circle = QPainterPath()
    circle.addEllipse(1, 1, size - 2, size - 2)
    painter.setClipPath(circle)
    painter.drawPixmap(
        (size - image.width()) // 2,
        (size - image.height()) // 2,
        image,
    )
    painter.end()
    return circular


def create_app_window_icon():
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = create_round_app_icon(size)
        if not pixmap.isNull():
            icon.addPixmap(pixmap)
    return icon


def create_volume_icon(volume, muted=False, size=32, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor(color)
    painter.scale(size / 28, size / 28)
    painter.setPen(
        QPen(
            color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)

    speaker = QPainterPath()
    speaker.moveTo(11, 5)
    speaker.lineTo(6, 9)
    speaker.lineTo(2, 9)
    speaker.lineTo(2, 15)
    speaker.lineTo(6, 15)
    speaker.lineTo(11, 19)
    speaker.closeSubpath()
    painter.drawPath(speaker)

    if muted:
        painter.drawLine(15, 9, 22, 16)
        painter.drawLine(22, 9, 15, 16)
    else:
        level = max(0, min(100, int(volume)))
        if level > 0:
            inner_wave = QPainterPath()
            inner_wave.moveTo(15, 8)
            inner_wave.cubicTo(18, 10, 18, 14, 15, 16)
            painter.drawPath(inner_wave)
        if level >= 45:
            outer_wave = QPainterPath()
            outer_wave.moveTo(18, 5)
            outer_wave.cubicTo(23, 9, 23, 15, 18, 19)
            painter.drawPath(outer_wave)
        if level >= 80:
            loud_wave = QPainterPath()
            loud_wave.moveTo(21, 2)
            loud_wave.cubicTo(28, 8, 28, 16, 21, 22)
            painter.drawPath(loud_wave)

    painter.end()
    return icon


def create_frame_icon(kind, size=32, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor(color)
    pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "fullscreen":
        pen.setWidthF(2.5)
        painter.setPen(pen)
        painter.drawLine(7, 14, 7, 7)
        painter.drawLine(7, 7, 14, 7)
        painter.drawLine(18, 7, 25, 7)
        painter.drawLine(25, 7, 25, 14)
        painter.drawLine(25, 18, 25, 25)
        painter.drawLine(25, 25, 18, 25)
        painter.drawLine(14, 25, 7, 25)
        painter.drawLine(7, 25, 7, 18)
    elif kind == "exit_fullscreen":
        pen.setWidthF(2.5)
        painter.setPen(pen)
        painter.drawLine(7, 7, 7, 12)
        painter.drawLine(7, 12, 12, 12)
        painter.drawLine(25, 7, 20, 7)
        painter.drawLine(20, 7, 20, 12)
        painter.drawLine(25, 25, 25, 20)
        painter.drawLine(25, 20, 20, 20)
        painter.drawLine(7, 25, 12, 25)
        painter.drawLine(12, 25, 12, 20)
    elif kind == "pip":
        painter.drawRoundedRect(5, 8, 22, 16, 2, 2)
        painter.setBrush(color)
        painter.drawRoundedRect(17, 16, 8, 6, 1, 1)
    elif kind == "more":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(4, 13, 6, 6)
        painter.drawEllipse(13, 13, 6, 6)
        painter.drawEllipse(22, 13, 6, 6)
    painter.end()
    return icon


def create_transport_icon(kind, size=24, color="#e8e8e8", repeat_one=False):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    pen = QPen(
        QColor(color),
        1.8,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "shuffle":
        painter.drawLine(4, 7, 8, 7)
        painter.drawLine(8, 7, 16, 17)
        painter.drawLine(16, 17, 20, 17)
        painter.drawLine(16, 14, 20, 17)
        painter.drawLine(16, 20, 20, 17)
        painter.drawLine(4, 17, 8, 17)
        painter.drawLine(8, 17, 16, 7)
        painter.drawLine(16, 7, 20, 7)
        painter.drawLine(16, 4, 20, 7)
        painter.drawLine(16, 10, 20, 7)
    elif kind == "previous":
        painter.drawLine(5, 5, 5, 19)
        painter.setBrush(QColor(color))
        previous = QPainterPath()
        previous.moveTo(18, 5)
        previous.lineTo(8, 12)
        previous.lineTo(18, 19)
        previous.closeSubpath()
        painter.drawPath(previous)
    elif kind == "next":
        painter.drawLine(19, 5, 19, 19)
        painter.setBrush(QColor(color))
        next_icon = QPainterPath()
        next_icon.moveTo(6, 5)
        next_icon.lineTo(16, 12)
        next_icon.lineTo(6, 19)
        next_icon.closeSubpath()
        painter.drawPath(next_icon)
    elif kind == "play":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        play_icon = QPainterPath()
        play_icon.moveTo(7, 4)
        play_icon.lineTo(20, 12)
        play_icon.lineTo(7, 20)
        play_icon.closeSubpath()
        painter.drawPath(play_icon)
    elif kind == "pause":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(6, 4, 4, 16, 1, 1)
        painter.drawRoundedRect(14, 4, 4, 16, 1, 1)
    elif kind == "repeat":
        top_arrow = QPainterPath()
        top_arrow.moveTo(17, 2)
        top_arrow.lineTo(21, 6)
        top_arrow.lineTo(17, 10)
        painter.drawPath(top_arrow)

        top_loop = QPainterPath()
        top_loop.moveTo(3, 11)
        top_loop.lineTo(3, 9)
        top_loop.cubicTo(3, 7.3, 4.3, 6, 6, 6)
        top_loop.lineTo(20, 6)
        painter.drawPath(top_loop)

        bottom_arrow = QPainterPath()
        bottom_arrow.moveTo(7, 14)
        bottom_arrow.lineTo(3, 18)
        bottom_arrow.lineTo(7, 22)
        painter.drawPath(bottom_arrow)

        bottom_loop = QPainterPath()
        bottom_loop.moveTo(21, 13)
        bottom_loop.lineTo(21, 15)
        bottom_loop.cubicTo(21, 16.7, 19.7, 18, 18, 18)
        bottom_loop.lineTo(4, 18)
        painter.drawPath(bottom_loop)
        if repeat_one:
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            painter.drawText(9, 16, "1")

    painter.end()
    return icon


def create_music_note_icon(size=24, color="#aab2bf"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            2.2,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(7, 17, 7, 5)
    painter.drawLine(7, 5, 18, 2)
    painter.drawLine(18, 2, 18, 14)
    painter.drawLine(7, 9, 18, 6)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(3, 15, 8, 8)
    painter.drawEllipse(14, 12, 8, 8)
    painter.end()
    return icon


def create_audio_file_icon(size=16, color="#2B86BE"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(3, 3, 18, 18, 2, 2)
    for x, height in ((8, 5), (12, 10), (16, 7)):
        painter.drawLine(x, 17, x, 17 - height)
    painter.end()
    return icon


def create_artist_avatar(size=160):
    avatar = QPixmap(size, size)
    avatar.fill(Qt.GlobalColor.transparent)
    painter = QPainter(avatar)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#30343c"), max(1, size / 160)))
    painter.setBrush(QColor("#17181d"))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.scale(size / 160, size / 160)
    painter.setPen(
        QPen(
            QColor("#d1d5db"),
            3,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(68, 53, 24, 24)
    shoulders = QPainterPath()
    shoulders.moveTo(59, 91)
    shoulders.cubicTo(59, 83, 65, 80, 72, 80)
    shoulders.lineTo(88, 80)
    shoulders.cubicTo(95, 80, 101, 83, 101, 91)
    shoulders.cubicTo(101, 100, 94, 105, 80, 105)
    shoulders.cubicTo(66, 105, 59, 100, 59, 91)
    painter.drawPath(shoulders)
    painter.end()
    return avatar


def create_playlist_entry_icon(size=20, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            1.7,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(2.5, 2.5, 12, 13, 1.5, 1.5)
    painter.drawLine(6, 3.5, 6, 14.5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    for y in (5, 8, 11):
        painter.drawEllipse(3.5, y, 1.4, 1.4)
    painter.setPen(
        QPen(
            QColor(color),
            1.7,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(13, 17, 13, 7)
    painter.drawLine(13, 7, 19, 5)
    painter.drawLine(19, 5, 19, 15)
    painter.drawLine(13, 10, 19, 8)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(9, 16, 6, 4)
    painter.drawEllipse(15, 14, 6, 4)
    painter.end()
    return icon


def create_home_icon(size=20, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(3, 11, 12, 4)
    painter.drawLine(12, 4, 21, 11)
    painter.drawLine(5.5, 9.5, 5.5, 20)
    painter.drawLine(18.5, 9.5, 18.5, 20)
    painter.drawLine(5.5, 20, 18.5, 20)
    painter.drawRoundedRect(9.5, 13, 5, 7, 0.8, 0.8)
    painter.end()
    return icon


def create_video_library_icon(size=20, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            1.7,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(5, 2.5, 14, 19, 2, 2)
    painter.drawLine(8, 3.5, 8, 20.5)
    painter.drawLine(16, 3.5, 16, 20.5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    for y in (5, 10, 15):
        painter.drawEllipse(6.3, y, 1.4, 1.4)
        painter.drawEllipse(16.3, y, 1.4, 1.4)
    painter.end()
    return icon


def create_video_folder_icon(size=40, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 32, size / 32)
    painter.setPen(
        QPen(
            QColor(color),
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(3, 10, 26, 18, 2, 2)
    painter.drawLine(4, 10, 4, 6)
    painter.drawLine(4, 6, 13, 6)
    painter.drawLine(13, 6, 16, 10)
    painter.end()
    return icon


def create_navigation_icon(kind, size=20, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            2.2 if kind == "settings" else 1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "settings":
        for angle in range(0, 360, 45):
            painter.save()
            painter.translate(12, 12)
            painter.rotate(angle)
            painter.drawLine(0, -7, 0, -10)
            painter.restore()
        painter.drawEllipse(5, 5, 14, 14)
        painter.drawEllipse(10, 10, 4, 4)
    elif kind == "queue":
        painter.drawLine(12, 6, 21, 6)
        painter.drawLine(12, 12, 21, 12)
        painter.drawLine(12, 18, 21, 18)
        play = QPainterPath()
        play.moveTo(4, 5)
        play.lineTo(10, 12)
        play.lineTo(4, 19)
        play.closeSubpath()
        painter.setBrush(QColor(color))
        painter.drawPath(play)
    elif kind == "downloader":
        painter.drawLine(12, 3, 12, 15)
        painter.drawLine(7, 10, 12, 15)
        painter.drawLine(12, 15, 17, 10)
        painter.drawLine(4, 18, 4, 21)
        painter.drawLine(4, 21, 20, 21)
        painter.drawLine(20, 21, 20, 18)
    elif kind == "downloaded":
        painter.drawLine(3, 8, 21, 8)
        painter.drawLine(3, 8, 3, 19)
        painter.drawLine(3, 19, 21, 19)
        painter.drawLine(21, 19, 21, 8)
        painter.drawLine(3, 8, 6, 4)
        painter.drawLine(6, 4, 11, 4)
        painter.drawLine(11, 4, 13, 7)
        painter.drawLine(8, 14, 11, 17)
        painter.drawLine(11, 17, 17, 11)
    elif kind == "playlists":
        painter.drawRoundedRect(3, 3, 18, 18, 2, 2)
        for y in (8, 12, 16):
            painter.drawEllipse(6, y - 1, 2, 2)
            painter.drawLine(11, y, 18, y)

    painter.end()
    return icon


def create_player_menu_icon(kind, size=20, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(
        QPen(
            QColor(color),
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "properties":
        painter.drawEllipse(3, 3, 18, 18)
        painter.drawPoint(12, 8)
        painter.drawLine(12, 11, 12, 17)
    elif kind == "speed":
        painter.drawArc(4, 4, 16, 16, 0, 180 * 16)
        painter.drawLine(12, 12, 17, 8)
        painter.drawEllipse(10.5, 10.5, 3, 3)
    elif kind in ("back", "forward"):
        painter.drawArc(4, 4, 16, 16, 40 * 16, 280 * 16)
        if kind == "back":
            painter.drawLine(4, 6, 4, 11)
            painter.drawLine(4, 6, 9, 6)
        else:
            painter.drawLine(20, 6, 20, 11)
            painter.drawLine(20, 6, 15, 6)
    elif kind == "stop":
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(5, 5, 14, 14, 2, 2)
    elif kind == "rotate":
        painter.drawArc(4, 4, 16, 16, 35 * 16, 280 * 16)
        painter.drawLine(16, 4, 20, 5)
        painter.drawLine(20, 5, 19, 9)
    elif kind == "zoom":
        painter.drawLine(4, 9, 4, 4)
        painter.drawLine(4, 4, 9, 4)
        painter.drawLine(15, 4, 20, 4)
        painter.drawLine(20, 4, 20, 9)
        painter.drawLine(20, 15, 20, 20)
        painter.drawLine(20, 20, 15, 20)
        painter.drawLine(9, 20, 4, 20)
        painter.drawLine(4, 20, 4, 15)
    elif kind == "enhancements":
        for y, knob_x in ((6, 9), (12, 15), (18, 7)):
            painter.drawLine(4, y, 20, y)
            painter.setBrush(QColor(color))
            painter.drawEllipse(knob_x - 2, y - 2, 4, 4)
            painter.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "equalizer":
        for x, height in ((5, 8), (10, 15), (15, 11), (20, 18)):
            painter.drawLine(x, 4, x, 20)
            painter.drawLine(x - 2, height, x + 2, height)
    elif kind == "clipchamp":
        painter.drawRoundedRect(3, 5, 18, 14, 3, 3)
        painter.drawLine(8, 5, 8, 19)
        painter.drawLine(15, 5, 15, 19)
        painter.drawLine(3, 12, 21, 12)

    painter.end()
    return icon


def create_settings_icon(kind, size=24, color="#e8e8e8"):
    icon = QPixmap(size, size)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(
        QColor(color),
        1.8,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "folder":
        painter.drawRoundedRect(3, 7, 18, 13, 2, 2)
        painter.drawLine(4, 7, 4, 5)
        painter.drawLine(4, 5, 10, 5)
        painter.drawLine(10, 5, 12, 7)
    elif kind == "refresh":
        painter.drawArc(4, 4, 16, 16, 35 * 16, 285 * 16)
        painter.drawLine(16, 4, 20, 5)
        painter.drawLine(20, 5, 19, 9)
        painter.drawLine(8, 20, 4, 19)
        painter.drawLine(4, 19, 5, 15)
    elif kind == "theme":
        painter.drawRoundedRect(6, 3, 12, 13, 2, 2)
        painter.drawLine(9, 8, 15, 8)
        painter.drawLine(12, 16, 12, 21)
        painter.drawLine(9, 21, 15, 21)
    elif kind == "palette":
        painter.drawEllipse(3, 3, 18, 18)
        painter.setBrush(QColor(color))
        for x, y in ((8, 8), (14, 7), (7, 14), (14, 14)):
            painter.drawEllipse(x, y, 2, 2)
    elif kind == "history":
        painter.drawEllipse(3, 3, 18, 18)
        painter.drawLine(12, 6, 12, 12)
        painter.drawLine(12, 12, 16, 14)
    elif kind == "artwork":
        painter.drawRoundedRect(3, 4, 18, 16, 2, 2)
        painter.drawEllipse(7, 8, 3, 3)
        path = QPainterPath()
        path.moveTo(5, 17)
        path.lineTo(10, 12)
        path.lineTo(13, 15)
        path.lineTo(16, 11)
        path.lineTo(20, 17)
        painter.drawPath(path)
    elif kind == "download":
        painter.drawLine(12, 3, 12, 15)
        painter.drawLine(7, 11, 12, 16)
        painter.drawLine(12, 16, 17, 11)
        painter.drawLine(5, 20, 19, 20)
    elif kind == "about":
        painter.drawEllipse(3, 3, 18, 18)
        painter.drawPoint(12, 8)
        painter.drawLine(12, 11, 12, 17)

    painter.end()
    return icon


def create_playlist_cover(name, entries=None, size=220, artworks=None):
    cover = QPixmap(size, size)
    cover.fill(QColor("#252932"))
    painter = QPainter(cover)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    artworks = (
        artworks[:4] if isinstance(artworks, list) else []
    )
    artworks = [
        artwork
        for artwork in artworks
        if isinstance(artwork, QPixmap) and not artwork.isNull()
    ]

    def draw_artwork(artwork, x, y, tile_size, radius):
        scaled = artwork.scaled(
            tile_size,
            tile_size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        offset_x = (scaled.width() - tile_size) // 2
        offset_y = (scaled.height() - tile_size) // 2
        clip = QPainterPath()
        clip.addRoundedRect(x, y, tile_size, tile_size, radius, radius)
        painter.save()
        painter.setClipPath(clip)
        painter.drawPixmap(
            x,
            y,
            tile_size,
            tile_size,
            scaled,
            offset_x,
            offset_y,
            tile_size,
            tile_size,
        )
        painter.restore()

    tile_gap = 3
    if len(artworks) == 1:
        tile_size = size - tile_gap * 2
        draw_artwork(artworks[0], tile_gap, tile_gap, tile_size, 10)
    elif artworks:
        tile_size = (size - tile_gap * 3) // 2
        positions = (
            (tile_gap, tile_gap),
            (tile_size + tile_gap * 2, tile_gap),
            (tile_gap, tile_size + tile_gap * 2),
            (tile_size + tile_gap * 2, tile_size + tile_gap * 2),
        )
        for artwork, (x, y) in zip(artworks, positions):
            draw_artwork(artwork, x, y, tile_size, 5)
    else:
        x = tile_gap
        y = tile_gap
        tile_size = size - tile_gap * 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#303640"))
        painter.drawRoundedRect(x, y, tile_size, tile_size, 10, 10)
        note_size = max(20, tile_size // 3)
        note_icon = create_music_note_icon(note_size)
        painter.drawPixmap(
            x + (tile_size - note_size) // 2,
            y + (tile_size - note_size) // 2,
            note_icon,
        )
    painter.end()
    return cover


class StartupOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Widget)
        self.setObjectName("startupOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QWidget#startupOverlay { background: #202020; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand = QWidget()
        brand.setObjectName("startupBrandBlock")
        brand.setStyleSheet("background: transparent;")
        brand_layout = QVBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(12)
        icon = QLabel()
        icon.setObjectName("startupIcon")
        icon.setFixedSize(160, 160)
        icon.setPixmap(create_round_app_icon(160))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignCenter)
        tagline = QLabel("Play, discover, and download media")
        tagline.setObjectName("startupTagline")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tagline.setStyleSheet(
            "background: transparent; color: #e8e8e8; "
            "font-size: 18px; font-weight: 700; letter-spacing: 0.3px;"
        )
        brand_layout.addWidget(tagline, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(brand, 0, Qt.AlignmentFlag.AlignCenter)

    def resizeEvent(self, event):
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        super().resizeEvent(event)


def present_startup_window(window, startup_overlay):
    window.startup_overlay = startup_overlay
    window.show()
    startup_overlay.setGeometry(window.rect())
    startup_overlay.show()
    startup_overlay.raise_()
    QTimer.singleShot(0, window.showMaximized)


@lru_cache(maxsize=1)
def find_usable_ffmpeg():
    base_dir = Path(services.BASE_DIR).resolve()
    search_path = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        try:
            directory = Path(entry or os.getcwd()).resolve()
        except (OSError, RuntimeError):
            continue
        if directory != base_dir:
            search_path.append(entry)

    candidates = []
    for entry in search_path:
        directory = Path(entry)
        candidates.extend(
            directory / executable
            for executable in ("ffmpeg.exe", "ffmpeg")
        )
    candidates.append(base_dir / "ffmpeg.exe")

    checked = set()
    for candidate in candidates:
        try:
            candidate = candidate.resolve()
        except (OSError, RuntimeError):
            continue
        if candidate in checked or not candidate.is_file():
            continue
        checked.add(candidate)
        try:
            result = services.run_media_tool(
                [str(candidate), "-bsfs"],
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            logging.warning(
                "FFmpeg candidate is unavailable at %s: %s",
                candidate,
                error,
            )
            continue
        output = "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )
        if result.returncode == 0 and re.search(
            r"(?m)^\s*ffmpeg version\b",
            output,
        ):
            return str(candidate)
        output_lines = output.splitlines()
        logging.warning(
            "FFmpeg candidate is incompatible at %s: %s",
            candidate,
            output_lines[0] if output_lines else (
                f"exited with status {result.returncode}"
            ),
        )
    return None


def configure_vlc_runtime():
    candidates = [Path(services.BASE_DIR) / "vlc"]
    candidates.extend(
        Path(program_files) / "VideoLAN" / "VLC"
        for program_files in (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
        )
        if program_files
    )

    for vlc_dir in candidates:
        libvlc = vlc_dir / "libvlc.dll"
        plugins = vlc_dir / "plugins"
        if libvlc.is_file() and plugins.is_dir():
            os.environ.setdefault("PYTHON_VLC_LIB_PATH", str(libvlc))
            os.environ.setdefault("PYTHON_VLC_MODULE_PATH", str(vlc_dir))
            os.environ.setdefault("VLC_PLUGIN_PATH", str(plugins))
            return vlc_dir

    os.environ.setdefault(
        "VLC_PLUGIN_PATH", r"C:\Program Files\VideoLAN\VLC\plugins"
    )
    return None


def download_runtime_options():
    options = {
        "quiet": True,
        "no_warnings": True,
        "remote_components": ["ejs:github"],
    }
    packaged_node = Path(services.BASE_DIR) / "node.exe"
    node_path = (
        str(packaged_node)
        if packaged_node.is_file()
        else shutil.which("node")
    )
    if not node_path:
        candidate = Path(
            os.environ.get("ProgramFiles", r"C:\Program Files")
        ) / "nodejs" / "node.exe"
        if candidate.is_file():
            node_path = str(candidate)
    if node_path:
        options["js_runtimes"] = {"node": {"path": node_path}}

    ffmpeg_path = find_usable_ffmpeg()
    if ffmpeg_path:
        options["ffmpeg_location"] = ffmpeg_path
    return options


def download_error_message(error):
    message = str(error).strip() or "The media request failed."
    normalized = message.casefold()
    if "403" in normalized and (
        "cloudflare" in normalized or "anti-bot challenge" in normalized
    ):
        return (
            "The site blocked automated access (HTTP 403). KielPlay can't "
            "bypass that restriction. Use the site's official download "
            "option or a direct media link the site permits you to save."
        )
    return message


YOUTUBE_DOWNLOAD_DISABLED_MESSAGE = (
    "YouTube downloads are disabled in KielPlay. Use the embedded player, "
    "or download media from another source only when permitted."
)
YOUTUBE_DOWNLOAD_HOSTS = (
    "youtube.com",
    "youtube-nocookie.com",
    "youtu.be",
    "googlevideo.com",
)


def is_youtube_download_url(url):
    if not isinstance(url, str):
        return False
    try:
        hostname = urlparse(url).hostname
    except ValueError:
        return False
    if not hostname:
        return False
    hostname = hostname.rstrip(".").casefold()
    return any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in YOUTUBE_DOWNLOAD_HOSTS
    )


def is_youtube_download_info(info):
    if not isinstance(info, dict):
        return False
    extractor = str(
        info.get("extractor_key")
        or info.get("ie_key")
        or info.get("extractor")
        or ""
    ).casefold()
    if extractor.startswith("youtube"):
        return True
    return any(
        is_youtube_download_url(info.get(key))
        for key in ("webpage_url", "original_url")
    )


def build_download_format_choices(info, ffmpeg_available=True):
    entries = info.get("entries")
    if info.get("_type") in ("playlist", "multi_video") and entries is not None:
        count = info.get("playlist_count")
        if not count and isinstance(entries, (list, tuple)):
            count = sum(1 for entry in entries if entry)
        label = f"Playlist · {count} videos" if count else "Playlist"
        return [{
            "label": label,
            "format": "bv*+ba/best" if ffmpeg_available else "best",
            "is_playlist": True,
        }]

    video_formats = {}
    audio_formats = {}
    for media_format in info.get("formats", []):
        format_id = media_format.get("format_id")
        if not format_id:
            continue
        extension = str(media_format.get("ext") or "").upper() or "AUTO"
        size = media_format.get("filesize") or media_format.get("filesize_approx")
        try:
            size_bytes = (
                int(size)
                if size is not None and not isinstance(size, bool)
                else None
            )
        except (TypeError, ValueError, OverflowError):
            size_bytes = None
        if size_bytes is not None and size_bytes <= 0:
            size_bytes = None
        size_label = (
            services.format_size(size_bytes)
            if size_bytes is not None
            else "Unknown size"
        )
        vcodec = media_format.get("vcodec")
        acodec = media_format.get("acodec")
        height = media_format.get("height")
        if vcodec and vcodec != "none" and height:
            if acodec == "none" and not ffmpeg_available:
                continue
            key = (height, extension)
            video_formats.setdefault(key, {
                "format_id": format_id,
                "label": f"{height}p · {extension} · {size_label}",
                "height": height,
                "is_playlist": False,
                "estimated_size": size_bytes,
                "format": (
                    f"{format_id}+bestaudio/best"
                    if acodec == "none"
                    else f"{format_id}/best"
                ),
            })
        elif acodec and acodec != "none":
            bitrate = media_format.get("abr")
            try:
                bitrate = float(bitrate or 0)
            except (TypeError, ValueError):
                bitrate = 0
            bitrate_label = f" · {bitrate:g} kb/s" if bitrate else ""
            key = (extension, bitrate)
            audio_formats.setdefault(key, {
                "format_id": format_id,
                "label": f"Audio · {extension}{bitrate_label} · {size_label}",
                "height": 0,
                "is_playlist": False,
                "estimated_size": size_bytes,
                "format": f"{format_id}/bestaudio",
            })

    choices = sorted(
        video_formats.values(),
        key=lambda item: (item["height"], item["label"]),
        reverse=True,
    )
    choices.extend(
        sorted(
            audio_formats.values(),
            key=lambda item: item["label"],
        )
    )
    if not ffmpeg_available and not video_formats:
        choices.insert(0, {
            "label": "Best available video (single file)",
            "format": "best",
            "is_playlist": False,
        })
    if not choices:
        choices.append({
            "label": (
                "Best available (single file)"
                if not ffmpeg_available
                else "Best available"
            ),
            "format": "best",
            "is_playlist": False,
        })
    return choices


class DownloadFormatSignals(QObject):
    loaded = Signal(int, str, str, object)
    failed = Signal(int, str)


class DownloadFormatWorker(QRunnable):
    def __init__(self, request_id, url):
        super().__init__()
        self.request_id = request_id
        self.url = url
        self.signals = DownloadFormatSignals()

    def run(self):
        try:
            if is_youtube_download_url(self.url):
                raise ValueError(YOUTUBE_DOWNLOAD_DISABLED_MESSAGE)

            import yt_dlp

            options = download_runtime_options()
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(self.url, download=False)
            if not isinstance(info, dict):
                raise ValueError("The link did not return media information.")
            if is_youtube_download_info(info):
                raise ValueError(YOUTUBE_DOWNLOAD_DISABLED_MESSAGE)
            title = str(info.get("title") or "Untitled media")
            choices = build_download_format_choices(
                info,
                ffmpeg_available=bool(options.get("ffmpeg_location")),
            )
        except Exception as error:
            message = download_error_message(error)
            self.signals.failed.emit(self.request_id, message)
            return
        self.signals.loaded.emit(self.request_id, self.url, title, choices)


class SourceDownloadPrepareSignals(QObject):
    ready = Signal(int, object)
    failed = Signal(int, str)


class SourceDownloadPrepareWorker(QRunnable):
    def __init__(self, request_id, item):
        super().__init__()
        self.request_id = request_id
        self.item = dict(item)
        self.signals = SourceDownloadPrepareSignals()

    def run(self):
        try:
            source = self.item.get("source")
            if source == "Internet Archive":
                media = services.MediaServices.get_archive_media_file(self.item)
            elif source == "PeerTube":
                if not self.item.get("download_allowed"):
                    raise ValueError(
                        "PeerTube has no verified open-download license for this item."
                    )
                media = services.MediaServices.get_peertube_media_file(self.item)
            else:
                raise ValueError(
                    f"{source or 'This provider'} has no verified download path."
                )

            license_name = media.get("license") or self.item.get("license", "")
            license_url = media.get("license_url") or self.item.get("license_url", "")
            if not media.get("download_allowed") or not services.MediaServices.is_open_download_license(
                license_name, license_url
            ):
                raise ValueError(
                    "A recognized open download license wasn't found for this item."
                )

            download_url = media.get("download_url")
            webpage_url = self.item.get("webpage_url")
            extension = (
                media.get("extension")
                or Path(urlparse(download_url or "").path).suffix.lower()
            )
            if download_url:
                if urlparse(download_url).scheme != "https":
                    raise ValueError("A secure direct download isn't available.")
                if extension.lower() not in services.SUPPORTED_MEDIA_EXTENSIONS:
                    raise ValueError("A supported audio or video file isn't available.")
            elif source != "PeerTube" or not webpage_url:
                raise ValueError("A direct download link isn't available.")
            elif urlparse(webpage_url).scheme != "https":
                raise ValueError("A secure media page isn't available.")

            job = {
                "url": webpage_url or download_url,
                "title": self.item.get("title") or "Licensed media",
                "format": "bestvideo*+bestaudio/best",
                "format_label": f"Original · {license_name}",
                "is_playlist": False,
                "download_url": download_url,
                "extension": extension,
                "source": source,
                "license": license_name,
                "license_url": license_url,
                "download_allowed": True,
                "source_download": True,
            }
        except Exception as error:
            message = str(error).strip() or "This source can't be downloaded."
            self.signals.failed.emit(self.request_id, message)
            return
        self.signals.ready.emit(self.request_id, job)


class DownloadedMediaSignals(QObject):
    loaded = Signal(int, object, int)
    failed = Signal(int, str)


class DownloadedMediaWorker(QRunnable):
    def __init__(self, request_id, folders, recursive=False, extensions=None):
        super().__init__()
        self.request_id = request_id
        self.folders = [Path(folder) for folder in folders]
        self.recursive = recursive
        self.extensions = (
            set(extensions)
            if extensions is not None
            else services.VIDEO_FILE_EXTENSIONS
        )
        self.signals = DownloadedMediaSignals()

    def run(self):
        try:
            files = {}
            inaccessible = 0

            def record_path(path):
                nonlocal inaccessible
                try:
                    if (
                        not path.is_file()
                        or path.suffix.lower() not in self.extensions
                    ):
                        return
                    metadata = path.stat()
                except OSError:
                    inaccessible += 1
                    return
                key = os.path.normcase(os.path.abspath(str(path)))
                files[key] = {
                    "path": path,
                    "title": path.stem,
                    "extension": path.suffix.upper().lstrip("."),
                    "size": metadata.st_size,
                    "modified": metadata.st_mtime,
                    "mtime_ns": metadata.st_mtime_ns,
                }

            def record_scan_error(_error):
                nonlocal inaccessible
                inaccessible += 1

            for root in self.folders:
                try:
                    if not root.exists():
                        continue
                    if self.recursive:
                        for directory, subdirectories, filenames in os.walk(
                            root,
                            onerror=record_scan_error,
                            followlinks=False,
                        ):
                            subdirectories[:] = [
                                name for name in subdirectories
                                if not name.startswith(".")
                                and not os.path.islink(
                                    os.path.join(directory, name)
                                )
                            ]
                            for filename in filenames:
                                record_path(Path(directory) / filename)
                    else:
                        for path in root.iterdir():
                            record_path(path)
                except OSError:
                    inaccessible += 1

            entries = sorted(
                files.values(),
                key=lambda entry: entry["modified"],
                reverse=True,
            )
        except Exception as error:
            message = str(error).strip() or "Couldn't scan media files."
            self.signals.failed.emit(self.request_id, message)
            return
        self.signals.loaded.emit(self.request_id, entries, inaccessible)


class VideoMetadataSignals(QObject):
    loaded = Signal(int, str, object, object)


class VlcVideoFrameBridge(QObject):
    frame_ready = Signal(object)
    _deliver_latest = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._frame_lock = threading.Lock()
        self._pending_frame = None
        self._delivery_queued = False
        self._deliver_latest.connect(
            self._emit_latest_frame,
            Qt.ConnectionType.QueuedConnection,
        )

    def publish(self, frame):
        with self._frame_lock:
            self._pending_frame = frame
            if self._delivery_queued:
                return
            self._delivery_queued = True
        self._deliver_latest.emit()

    def _emit_latest_frame(self):
        with self._frame_lock:
            frame = self._pending_frame
            self._pending_frame = None
            self._delivery_queued = False
        if frame is not None:
            self.frame_ready.emit(frame)


class VlcVideoFrameRenderer:
    MAX_WIDTH = 1920
    MAX_HEIGHT = 1080
    BUFFER_ALIGNMENT = 32

    def __init__(self, vlc_module, frame_bridge):
        self._frame_bridge = frame_bridge
        self._condition = threading.Condition()
        self._buffers = []
        self._free_buffers = deque()
        self._width = 0
        self._height = 0
        self._pitch = 0
        self._closed = False
        self._lock_callback = vlc_module.CallbackDecorators.VideoLockCb(
            self._lock_frame
        )
        self._unlock_callback = vlc_module.CallbackDecorators.VideoUnlockCb(
            self._unlock_frame
        )
        self._display_callback = vlc_module.CallbackDecorators.VideoDisplayCb(
            self._display_frame
        )
        self._format_callback_type = ctypes.CFUNCTYPE(
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_char),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        )
        self._cleanup_callback_type = ctypes.CFUNCTYPE(
            None,
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._format_callback = self._format_callback_type(
            self._setup_format
        )
        self._cleanup_callback = self._cleanup_callback_type(
            self._cleanup_format
        )

    def configure(self, player):
        player.video_set_callbacks(
            self._lock_callback,
            self._unlock_callback,
            self._display_callback,
            None,
        )
        player.video_set_format_callbacks(
            self._format_callback,
            self._cleanup_callback,
        )

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def _setup_format(
        self,
        _opaque,
        chroma,
        width,
        height,
        pitches,
        lines,
    ):
        try:
            source_width = int(width[0])
            source_height = int(height[0])
            if source_width < 1 or source_height < 1:
                return 0
            scale = min(
                1.0,
                self.MAX_WIDTH / source_width,
                self.MAX_HEIGHT / source_height,
            )
            frame_width = max(2, int(source_width * scale) & ~1)
            frame_height = max(2, int(source_height * scale) & ~1)
            pitch = (
                (frame_width * 4 + self.BUFFER_ALIGNMENT - 1)
                // self.BUFFER_ALIGNMENT
                * self.BUFFER_ALIGNMENT
            )
            buffer_size = pitch * frame_height
            buffers = []
            for _ in range(3):
                raw_buffer = ctypes.create_string_buffer(
                    buffer_size + self.BUFFER_ALIGNMENT - 1
                )
                address = ctypes.addressof(raw_buffer)
                address += (-address) % self.BUFFER_ALIGNMENT
                pixels = (ctypes.c_ubyte * buffer_size).from_address(address)
                buffers.append((raw_buffer, pixels))

            ctypes.memmove(chroma, b"RV32", 4)
            width[0] = frame_width
            height[0] = frame_height
            pitches[0] = pitch
            lines[0] = frame_height
            with self._condition:
                self._width = frame_width
                self._height = frame_height
                self._pitch = pitch
                self._buffers = buffers
                self._free_buffers = deque(range(len(buffers)))
                self._closed = False
                self._condition.notify_all()
            return 1
        except Exception:
            logging.exception("Couldn't configure VLC's shared video frames.")
            return 0

    def _cleanup_format(self, _opaque):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def _lock_frame(self, _opaque, planes):
        try:
            with self._condition:
                while not self._free_buffers and not self._closed:
                    self._condition.wait()
                if self._closed or not self._buffers:
                    return 0
                index = self._free_buffers.popleft()
                planes[0] = ctypes.addressof(self._buffers[index][1])
                return index + 1
        except Exception:
            logging.exception("Couldn't lock a VLC video frame.")
            return 0

    def _unlock_frame(self, _opaque, _picture, _planes):
        return

    def _display_frame(self, _opaque, picture):
        index = -1
        try:
            index = int(picture) - 1
            with self._condition:
                if (
                    self._closed
                    or index < 0
                    or index >= len(self._buffers)
                ):
                    return
                pixels = self._buffers[index][1]
                width = self._width
                height = self._height
                pitch = self._pitch

            image = QImage(
                pixels,
                width,
                height,
                pitch,
                QImage.Format.Format_RGB32,
            ).copy()
            self._frame_bridge.publish(image)
        except Exception:
            logging.exception("Couldn't publish a decoded VLC video frame.")
        finally:
            with self._condition:
                if not self._closed and 0 <= index < len(self._buffers):
                    self._free_buffers.append(index)
                    self._condition.notify()


class VideoMetadataWorker(QRunnable):
    def __init__(self, request_id, path):
        super().__init__()
        self.request_id = request_id
        self.path = str(path)
        self.signals = VideoMetadataSignals()

    def run(self):
        ffmpeg_path = find_usable_ffmpeg()
        ffmpeg = Path(ffmpeg_path) if ffmpeg_path else None
        ffprobe = (
            ffmpeg.with_name("ffprobe.exe")
            if ffmpeg is not None
            else None
        )
        duration_ms = services.MediaServices.read_video_duration_with_ffprobe(
            self.path,
            ffprobe_path=ffprobe,
        )
        thumbnail = None
        sidecar = services.MediaServices.find_download_thumbnail(
            Path(self.path)
        )
        if sidecar is not None:
            image = QImage(str(sidecar))
            if not image.isNull():
                thumbnail = image

        if (
            thumbnail is None
            and ffmpeg is not None
            and ffmpeg.is_file()
        ):
            preferred_seek = (
                min(3.0, duration_ms / 2000)
                if duration_ms and duration_ms > 0
                else 1.0
            )
            seek_positions = [preferred_seek]
            if preferred_seek > 0:
                seek_positions.append(0.0)
            for seek_seconds in seek_positions:
                try:
                    result = services.run_media_tool(
                        [
                            str(ffmpeg),
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-ss",
                            str(seek_seconds),
                            "-i",
                            self.path,
                            "-frames:v",
                            "1",
                            "-vf",
                            "scale=320:180:force_original_aspect_ratio=decrease,"
                            "pad=320:180:(ow-iw)/2:(oh-ih)/2",
                            "-f",
                            "image2pipe",
                            "-vcodec",
                            "mjpeg",
                            "pipe:1",
                        ],
                        timeout=12,
                        text=False,
                    )
                    if result.returncode == 0 and result.stdout:
                        image = QImage.fromData(result.stdout)
                        if not image.isNull():
                            thumbnail = image
                            break
                except (OSError, subprocess.TimeoutExpired):
                    logging.debug(
                        "Couldn't create a video thumbnail for %s at %.2fs",
                        self.path,
                        seek_seconds,
                        exc_info=True,
                    )
        self.signals.loaded.emit(
            self.request_id,
            self.path,
            duration_ms,
            thumbnail,
            )


class MusicMetadataSignals(QObject):
    loaded = Signal(int, str, object)


class MusicMetadataWorker(QRunnable):
    def __init__(self, request_id, media_path):
        super().__init__()
        self.request_id = request_id
        self.media_path = Path(media_path)
        self.signals = MusicMetadataSignals(QApplication.instance())

    def run(self):
        path = self.media_path
        metadata = {"title": path.stem}
        try:
            audio = services.MutagenFile(path, easy=True)
            if audio is not None:
                tags = audio.tags or {}
                for field in ("title", "artist", "album", "genre"):
                    value = tags.get(field)
                    if isinstance(value, (list, tuple)):
                        value = value[0] if value else None
                    if value:
                        metadata[field] = str(value)
                date_value = tags.get("date") or tags.get("year")
                if isinstance(date_value, (list, tuple)):
                    date_value = date_value[0] if date_value else None
                if date_value:
                    year = re.search(r"\d{4}", str(date_value))
                    if year:
                        metadata["year"] = year.group(0)
                duration = getattr(getattr(audio, "info", None), "length", 0)
                if duration:
                    metadata["duration_ms"] = int(duration * 1000)
        except (services.MutagenError, OSError, ValueError):
            logging.debug(
                "Couldn't read music metadata for %s",
                path,
                exc_info=True,
            )
        try:
            file_stat = path.stat()
            metadata["mtime_ns"] = file_stat.st_mtime_ns
            metadata["size"] = file_stat.st_size
        except OSError:
            pass
        self.signals.loaded.emit(self.request_id, str(path), metadata)


class MusicArtworkSignals(QObject):
    loaded = Signal(int, str, QImage)
    failed = Signal(int, str, str)


class MusicArtworkWorker(QRunnable):
    def __init__(self, request_id, media_path, allow_online):
        super().__init__()
        self.request_id = request_id
        self.media_path = Path(media_path)
        self.allow_online = allow_online
        self.signals = MusicArtworkSignals(QApplication.instance())

    @staticmethod
    def cache_path_for(path):
        file_stat = path.stat()
        cache_key = hashlib.sha256(
            f"{path.resolve()}:{file_stat.st_mtime_ns}:{file_stat.st_size}".encode(
                "utf-8"
            )
        ).hexdigest()
        return Path(services.THUMBNAIL_CACHE_DIR) / f"album_{cache_key}.img"

    @staticmethod
    def load_online_artwork(path):
        audio = services.MutagenFile(path, easy=True)
        tags = audio.tags if audio is not None else None
        title = services.MediaServices.music_tag_value(tags, "title") or path.stem
        artist = services.MediaServices.music_tag_value(tags, "artist")
        album = services.MediaServices.music_tag_value(tags, "album")
        term = " ".join(value for value in (title, artist, album) if value)
        if not term:
            return None
        response = services.requests.get(
            "https://itunes.apple.com/search",
            params={"term": term, "entity": "song", "limit": 12},
            headers={"User-Agent": "KielPlay/1.0"},
            timeout=(3, 8),
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results", []) if isinstance(payload, dict) else []
        if not isinstance(results, list):
            return None
        normalized_title = re.sub(r"[^a-z0-9]", "", title.casefold())
        normalized_artist = re.sub(r"[^a-z0-9]", "", artist.casefold())
        match = next(
            (
                result
                for result in results
                if isinstance(result, dict)
                and re.sub(
                    r"[^a-z0-9]",
                    "",
                    str(result.get("trackName", "")).casefold(),
                ) == normalized_title
                and (
                    not normalized_artist
                    or re.sub(
                        r"[^a-z0-9]",
                        "",
                        str(result.get("artistName", "")).casefold(),
                    ) == normalized_artist
                )
            ),
            None,
        )
        if match is None:
            return None
        artwork_url = match.get("artworkUrl100") or match.get("artworkUrl60")
        parsed_url = urlparse(artwork_url) if isinstance(artwork_url, str) else None
        if parsed_url is None or parsed_url.scheme != "https" or not parsed_url.netloc:
            return None
        artwork_url = artwork_url.replace("100x100bb", "600x600bb")
        artwork_response = services.requests.get(
            artwork_url,
            headers={"User-Agent": "KielPlay/1.0"},
            timeout=(3, 8),
        )
        artwork_response.raise_for_status()
        return artwork_response.content

    def run(self):
        path = self.media_path
        try:
            cache_path = self.cache_path_for(path)
        except OSError:
            self.signals.loaded.emit(self.request_id, str(path), QImage())
            return

        image_data = None
        try:
            image_data = cache_path.read_bytes()
        except OSError:
            pass
        image = QImage.fromData(image_data) if image_data else QImage()
        if not image.isNull():
            self.signals.loaded.emit(self.request_id, str(path), image)
            return

        try:
            image_data = services.MediaServices.extract_playlist_album_artwork(path)
        except (services.MutagenError, OSError, ValueError):
            logging.debug(
                "Couldn't read embedded music artwork for %s",
                path,
                exc_info=True,
            )
            image_data = None

        if not image_data:
            try:
                sidecar = services.MediaServices.find_download_thumbnail(path)
            except OSError:
                logging.debug(
                    "Couldn't locate music artwork sidecar for %s",
                    path,
                    exc_info=True,
                )
                sidecar = None
            if sidecar is not None:
                try:
                    image_data = sidecar.read_bytes()
                except OSError:
                    logging.debug(
                        "Couldn't read music artwork sidecar %s",
                        sidecar,
                        exc_info=True,
                    )

        if not image_data and self.allow_online:
            marker = cache_path.with_suffix(".none")
            should_lookup = True
            try:
                should_lookup = time.time() - marker.stat().st_mtime >= 5 * 60
            except FileNotFoundError:
                pass
            except OSError:
                logging.warning(
                    "Couldn't inspect the missing-art marker for %s",
                    path,
                    exc_info=True,
                )
            if should_lookup:
                try:
                    image_data = self.load_online_artwork(path)
                except services.requests.RequestException:
                    logging.warning(
                        "Online album-art lookup failed for %s",
                        path,
                        exc_info=True,
                    )
                    self.signals.failed.emit(
                        self.request_id,
                        str(path),
                        "Online album-art lookup failed. Check your internet connection.",
                    )
                except (services.MutagenError, OSError, ValueError):
                    logging.debug(
                        "Online album-art lookup failed for %s",
                        path,
                        exc_info=True,
                    )
                if not image_data:
                    try:
                        marker.touch()
                    except OSError:
                        logging.debug(
                            "Couldn't cache the missing-art marker at %s",
                            marker,
                            exc_info=True,
                        )

        image = QImage.fromData(image_data) if image_data else QImage()
        if not image.isNull():
            try:
                cache_path.write_bytes(image_data)
            except OSError:
                logging.debug(
                    "Couldn't cache music artwork at %s",
                    cache_path,
                    exc_info=True,
                )
        self.signals.loaded.emit(self.request_id, str(path), image)


class DownloadSignals(QObject):
    progress = Signal(int, int, str)
    completed = Signal(int, str)
    failed = Signal(int, str)
    cancelled = Signal(int)


class DownloadCancelled(Exception):
    pass


class DownloadWorker(QRunnable):
    def __init__(self, job, output_dir):
        super().__init__()
        self.job = dict(job)
        self.output_dir = Path(output_dir)
        self.signals = DownloadSignals()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._cancel_event = threading.Event()
        self._partial_files = set()

    def pause(self):
        self._resume_event.clear()

    def resume(self):
        self._resume_event.set()

    def cancel(self):
        self._cancel_event.set()
        self._resume_event.set()

    def wait_for_control(self):
        while not self._resume_event.wait(0.1):
            if self._cancel_event.is_set():
                raise DownloadCancelled()
        if self._cancel_event.is_set():
            raise DownloadCancelled()

    def track_partial_file(self, path):
        candidate = Path(path)
        try:
            resolved_path = candidate.resolve()
            resolved_output_dir = self.output_dir.resolve()
            resolved_path.relative_to(resolved_output_dir)
        except (OSError, ValueError):
            return
        if resolved_path.name.endswith(".part"):
            self._partial_files.add(resolved_path)

    def remove_partial_files(self):
        for path in self._partial_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.warning(
                    "Couldn't remove incomplete download %s",
                    path,
                    exc_info=True,
                )

    def report_progress(self, progress):
        temporary_name = progress.get("tmpfilename")
        if temporary_name:
            self.track_partial_file(temporary_name)
        elif progress.get("status") == "downloading":
            filename = progress.get("filename")
            if filename:
                self.track_partial_file(f"{filename}.part")
        self.wait_for_control()
        status = progress.get("status")
        if status == "finished":
            self.signals.progress.emit(
                self.job["id"],
                100,
                "Download received; processing media…",
            )
            return
        if status != "downloading":
            return

        downloaded = int(progress.get("downloaded_bytes") or 0)
        total = int(
            progress.get("total_bytes")
            or progress.get("total_bytes_estimate")
            or 0
        )
        percent = max(0, min(100, int(downloaded * 100 / total))) if total else -1
        message = (
            f"{percent}% · {services.format_size(downloaded)} / "
            f"{services.format_size(total)}"
            if total
            else f"Downloaded {services.format_size(downloaded)}"
        )
        speed = progress.get("speed")
        if speed:
            message += f" · {services.format_size(speed)}/s"
        eta = progress.get("eta")
        if eta is not None:
            message += f" · ETA {int(eta)}s"
        self.signals.progress.emit(self.job["id"], percent, message)

    def run(self):
        try:
            self.wait_for_control()
            self.output_dir.mkdir(parents=True, exist_ok=True)
            if self.job.get("source_download"):
                if (
                    not self.job.get("download_allowed")
                    or not services.MediaServices.is_open_download_license(
                        self.job.get("license", ""),
                        self.job.get("license_url", ""),
                    )
                ):
                    raise ValueError(
                        "A recognized open download license is required."
                    )
                if self.job.get("download_url"):
                    self.download_licensed_file()
                    self.signals.completed.emit(
                        self.job["id"], str(self.output_dir)
                    )
                    return

            if is_youtube_download_url(self.job.get("url")):
                raise ValueError(YOUTUBE_DOWNLOAD_DISABLED_MESSAGE)

            import yt_dlp

            youtube_download_blocked = threading.Event()

            def reject_youtube_download(info, *, incomplete=False):
                if is_youtube_download_info(info):
                    youtube_download_blocked.set()
                    return YOUTUBE_DOWNLOAD_DISABLED_MESSAGE
                return None

            options = download_runtime_options()
            options.update({
                "format": self.job["format"],
                "outtmpl": str(self.output_dir / "%(title)s.%(ext)s"),
                "noplaylist": not self.job.get("is_playlist", False),
                "nooverwrites": True,
                "writethumbnail": True,
                "windowsfilenames": os.name == "nt",
                "progress_hooks": [self.report_progress],
                "match_filter": reject_youtube_download,
            })
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.download([self.job["url"]])
            if youtube_download_blocked.is_set():
                raise ValueError(YOUTUBE_DOWNLOAD_DISABLED_MESSAGE)
            self.wait_for_control()
        except DownloadCancelled:
            self.remove_partial_files()
            self.signals.cancelled.emit(self.job["id"])
            return
        except Exception as error:
            if self._cancel_event.is_set():
                self.remove_partial_files()
                self.signals.cancelled.emit(self.job["id"])
                return
            message = download_error_message(error)
            self.signals.failed.emit(self.job["id"], message)
            return
        self.signals.completed.emit(self.job["id"], str(self.output_dir))

    def download_licensed_file(self):
        download_url = self.job["download_url"]
        if urlparse(download_url).scheme != "https":
            raise ValueError("A secure direct download isn't available.")

        extension = (self.job.get("extension") or "").lower()
        if extension not in services.SUPPORTED_MEDIA_EXTENSIONS:
            raise ValueError("A supported audio or video file isn't available.")

        safe_title = re.sub(
            r'[<>:"/\\|?*\x00-\x1f]',
            "",
            str(self.job.get("title") or "Licensed media"),
        ).strip(" .")
        safe_title = safe_title[:140] or "Licensed media"
        target = self.output_dir / f"{safe_title}{extension}"
        duplicate = 1
        while target.exists():
            target = self.output_dir / f"{safe_title} ({duplicate}){extension}"
            duplicate += 1
        partial_path = target.with_name(target.name + ".part")

        try:
            with services.requests.get(
                download_url,
                headers={"User-Agent": "KielPlay/1.0"},
                stream=True,
                timeout=(10, 60),
            ) as response:
                response.raise_for_status()
                if urlparse(response.url).scheme != "https":
                    raise ValueError("The download redirected to an insecure URL.")
                content_type = response.headers.get("Content-Type", "").lower()
                if "text/html" in content_type:
                    raise ValueError("The provider returned a web page, not media.")
                try:
                    total = int(response.headers.get("Content-Length", 0) or 0)
                except (TypeError, ValueError):
                    total = 0

                downloaded = 0
                with partial_path.open("wb") as media_file:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        self.wait_for_control()
                        if not chunk:
                            continue
                        media_file.write(chunk)
                        downloaded += len(chunk)
                        percent = (
                            max(0, min(100, int(downloaded * 100 / total)))
                            if total else -1
                        )
                        message = (
                            f"{percent}% · {services.format_size(downloaded)} / "
                            f"{services.format_size(total)}"
                            if total
                            else f"Downloaded {services.format_size(downloaded)}"
                        )
                        self.signals.progress.emit(
                            self.job["id"], percent, message
                        )
                if downloaded == 0:
                    raise ValueError("The provider returned an empty media file.")
            os.replace(partial_path, target)
        except Exception:
            if partial_path.exists():
                try:
                    partial_path.unlink()
                except OSError:
                    logging.warning(
                        "Couldn't remove incomplete download %s",
                        partial_path,
                        exc_info=True,
                    )
            raise


class FeedSignals(QObject):
    loaded = Signal(int, object, bool, list)
    thumbnail_loaded = Signal(int, str, QImage)


class HomeFeedSignals(QObject):
    loaded = Signal(int, object, bool, list, object)


class HomeFeedWorker(QRunnable):
    def __init__(self, request_id, offset, label, query, page_cursors=None):
        super().__init__()
        self.request_id = request_id
        self.offset = offset
        self.label = label
        self.query = query
        self.page_cursors = dict(page_cursors or {})
        self.signals = HomeFeedSignals()

    def run(self):
        page = self.offset // HOME_BATCH_SIZE
        providers = list(services.HOME_SOURCES)
        if services.YOUTUBE_SEARCH_ENDPOINT:
            providers.append(services.YOUTUBE_SOURCE)
        if self.label in ("All", "Movies", "Videos") and page < services.KINO_CHECK_MAX_PAGES:
            providers.append(services.KINO_CHECK_SOURCE)

        tasks = []
        for provider in providers:
            query = self.query
            provider_offset = page * services.HOME_SOURCE_PAGE_SIZE
            page_size = services.HOME_SOURCE_PAGE_SIZE
            endpoint = ""
            cursor = None
            if provider == services.YOUTUBE_SOURCE:
                provider_offset = page * services.HOME_YOUTUBE_PAGE_SIZE
                page_size = services.HOME_YOUTUBE_PAGE_SIZE
                endpoint = services.YOUTUBE_SEARCH_ENDPOINT
                cursor = self.page_cursors.get(provider)
            elif provider == "Internet Archive" and self.label == "All":
                query = ""
            elif provider == "NASA" and self.label == "All":
                query = "space"
            elif provider == "Pixabay" and self.label == "All":
                query = "short nature and educational video clips"
            elif provider == services.KINO_CHECK_SOURCE:
                query = ""

            tasks.append(
                (provider, query, provider_offset, page_size, endpoint, cursor)
            )

        def fetch(task):
            provider, query, offset, page_size, endpoint, cursor = task
            try:
                result = services.MediaServices.fetch_source_query_page(
                    provider,
                    query,
                    offset,
                    page_size,
                    services.PEERTUBE_SEARCH_INSTANCE,
                    endpoint,
                    cursor,
                )
                if len(result) == 3:
                    items, has_more, next_cursor = result
                else:
                    items, has_more = result
                    next_cursor = None
                return provider, items, has_more, None, next_cursor
            except Exception as error:
                return provider, [], False, error, None

        with ThreadPoolExecutor(max_workers=min(8, max(1, len(tasks)))) as pool:
            pages = list(pool.map(fetch, tasks))

        items = []
        largest_page = max((len(result) for _, result, _, _, _ in pages), default=0)
        for item_index in range(largest_page):
            for _, results, _, _, _ in pages:
                if item_index < len(results):
                    items.append(results[item_index])

        errors = [
            provider for provider, _, _, error, _ in pages
            if error is not None
        ]
        has_more = any(more for _, _, more, _, _ in pages)
        next_cursors = {
            provider: cursor
            for provider, _, _, error, cursor in pages
            if provider == services.YOUTUBE_SOURCE and error is None
        }
        self.signals.loaded.emit(
            self.request_id,
            items,
            has_more,
            errors,
            next_cursors,
        )


class ThumbnailWorker(QRunnable):
    def __init__(self, request_id, url):
        super().__init__()
        self.request_id = request_id
        self.url = url
        self.signals = FeedSignals()

    def run(self):
        try:
            response = services.requests.get(
                self.url,
                headers={"User-Agent": "KielPlay/1.0"},
                timeout=(3, 8),
            )
            response.raise_for_status()
            image = QImage.fromData(response.content)
            if not image.isNull():
                self.signals.thumbnail_loaded.emit(
                    self.request_id,
                    self.url,
                    image,
                )
        except (services.requests.RequestException, OSError, ValueError):
            return


class ArchiveDurationSignals(QObject):
    loaded = Signal(int, str, int)
    failed = Signal(int, str, str)


class ArchiveDurationWorker(QRunnable):
    def __init__(self, request_id, item):
        super().__init__()
        self.request_id = request_id
        self.item = dict(item)
        self.identity = str(item.get("source_id") or item.get("id") or "")
        self.signals = ArchiveDurationSignals()

    def run(self):
        try:
            media = services.MediaServices.get_archive_media_file(self.item)
        except Exception as error:
            self.signals.failed.emit(
                self.request_id,
                self.identity,
                str(error) or "Archive metadata is unavailable.",
            )
            return
        duration = media.get("duration_seconds")
        if duration is None:
            self.signals.failed.emit(
                self.request_id,
                self.identity,
                "Archive metadata doesn't include a duration.",
            )
            return
        self.signals.loaded.emit(
            self.request_id,
            self.identity,
            duration,
        )


class VlcPlaybackSignals(QObject):
    ready = Signal(int, object, object)
    failed = Signal(int, str)


class VlcPlaybackWorker(QRunnable):
    def __init__(self, request_id, item, rotation=0):
        super().__init__()
        self.request_id = request_id
        self.item = dict(item)
        self.rotation = rotation
        self.signals = VlcPlaybackSignals()

    @staticmethod
    def resolve_stream_url(item):
        local_path = item.get("local_path")
        if local_path:
            path = Path(local_path)
            if not path.is_file():
                raise FileNotFoundError("This downloaded file is no longer available.")
            return path.resolve().as_uri()

        source = item.get("source")
        if source == "Internet Archive":
            media = services.MediaServices.get_archive_media_file(item)
        elif source == "PeerTube":
            media = services.MediaServices.get_peertube_media_file(item)
        else:
            media = {
                "url": item.get("stream_url") or item.get("download_url")
            }
        stream_url = media.get("url")
        if not stream_url:
            raise RuntimeError(f"{source or 'This source'} has no playable media URL.")
        return stream_url

    def run(self):
        instance = None
        player = None
        try:
            stream_url = self.resolve_stream_url(self.item)
            configure_vlc_runtime()
            import vlc

            instance = vlc.Instance("--no-osd")
            if instance is None:
                raise RuntimeError("VLC couldn't initialize the media player.")
            player = instance.media_player_new()
            media = instance.media_new(stream_url)
            headers = self.item.get("http_headers") or {}
            for name, option in (
                ("User-Agent", "http-user-agent"),
                ("Referer", "http-referrer"),
            ):
                if headers.get(name):
                    media.add_option(f":{option}={headers[name]}")
            if self.rotation:
                media.add_option(":video-filter=transform")
                media.add_option(f":transform-type={self.rotation}")
            player.set_media(media)
            self.signals.ready.emit(self.request_id, instance, player)
        except Exception as error:
            for resource in (player, instance):
                if resource is not None:
                    try:
                        resource.release()
                    except Exception:
                        logging.warning(
                            "Couldn't release a failed VLC playback resource.",
                            exc_info=True,
                        )
            self.signals.failed.emit(
                self.request_id,
                str(error) or "VLC couldn't start this media stream.",
            )


class HomeFeedModel(QAbstractListModel):
    ItemRole = Qt.ItemDataRole.UserRole + 1
    ThumbnailRole = Qt.ItemDataRole.UserRole + 2
    SkeletonRole = Qt.ItemDataRole.UserRole + 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self.images = OrderedDict()
        self.rows_by_thumbnail = {}
        self.loading_placeholder_count = 0

    def rowCount(self, parent=QModelIndex()):
        return (
            0
            if parent.isValid()
            else len(self.items) + self.loading_placeholder_count
        )

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < self.rowCount():
            return None
        if index.row() >= len(self.items):
            return True if role == self.SkeletonRole else None
        item = self.items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return item.get("title", "Untitled")
        if role == self.ItemRole:
            return item
        if role == self.ThumbnailRole:
            url = item.get("thumbnail") or item.get("catalog_poster")
            image = self.images.get(url)
            if image is not None:
                self.images.move_to_end(url)
            return image
        return None

    def roleNames(self):
        roles = super().roleNames()
        roles[self.ItemRole] = b"item"
        roles[self.ThumbnailRole] = b"thumbnail"
        roles[self.SkeletonRole] = b"skeleton"
        return roles

    def append_items(self, items):
        if not items:
            return
        self.set_loading_placeholder_count(0)
        first = len(self.items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        for item in items:
            self.items.append(item)
            url = item.get("thumbnail") or item.get("catalog_poster")
            if url:
                self.rows_by_thumbnail.setdefault(url, []).append(
                    len(self.items) - 1
                )
        self.endInsertRows()

    def set_loading_placeholder_count(self, count):
        count = max(0, int(count))
        if count == self.loading_placeholder_count:
            return
        if self.loading_placeholder_count:
            first = len(self.items)
            last = first + self.loading_placeholder_count - 1
            self.beginRemoveRows(QModelIndex(), first, last)
            self.loading_placeholder_count = 0
            self.endRemoveRows()
        if count:
            first = len(self.items)
            self.beginInsertRows(QModelIndex(), first, first + count - 1)
            self.loading_placeholder_count = count
            self.endInsertRows()

    def clear(self):
        self.beginResetModel()
        self.items.clear()
        self.rows_by_thumbnail.clear()
        self.loading_placeholder_count = 0
        self.endResetModel()

    def set_thumbnail(self, url, image):
        self.images[url] = image
        self.images.move_to_end(url)
        evicted_url = None
        if len(self.images) > THUMBNAIL_CACHE_SIZE:
            evicted_url, _image = self.images.popitem(last=False)
        for row in self.rows_by_thumbnail.get(url, ()):
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.ThumbnailRole])
        return evicted_url

    def set_duration(self, identity, duration):
        for row, item in enumerate(self.items):
            item_identity = str(item.get("source_id") or item.get("id") or "")
            if item.get("source") != "Internet Archive" or item_identity != identity:
                continue
            if duration is None:
                item["duration_label"] = "Duration unavailable"
            else:
                item["duration_seconds"] = duration
                item.pop("duration_label", None)
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.ItemRole])
            return

    def item_at(self, row):
        return self.items[row] if 0 <= row < len(self.items) else None


class VideoCardDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme_colors = {
            "surface": "#23252b",
            "window": "#14161a",
            "muted": "#7d8798",
            "text": "#f4f5f7",
            "secondary_text": "#a1a8b3",
            "duration_text": "#e5e7eb",
            "accent": "#2b86be",
            "hover": "#30343c",
            "border": "#383d47",
        }

    def set_theme(self, theme_colors):
        self.theme_colors = theme_colors

    def paint(self, painter, option, index):
        if index.data(HomeFeedModel.SkeletonRole):
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            HomeFeedSkeletonWidget.paint_card(
                painter,
                option.rect.adjusted(8, 8, -8, -8),
                QColor(self.theme_colors["hover"]),
                QColor(self.theme_colors["border"]),
            )
            painter.restore()
            return

        item = index.data(HomeFeedModel.ItemRole) or {}
        card = option.rect.adjusted(8, 8, -8, -8)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if hovered:
            painter.setPen(QPen(QColor(self.theme_colors["accent"]), 2))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.theme_colors["surface"]))
        painter.drawRoundedRect(card, 14, 14)

        image_rect = card.adjusted(10, 10, -10, -126)
        image = index.data(HomeFeedModel.ThumbnailRole)
        clip = QPainterPath()
        clip.addRoundedRect(image_rect, 10, 10)
        painter.save()
        painter.setClipPath(clip)
        if isinstance(image, QImage) and not image.isNull():
            scaled = image.scaled(
                image_rect.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            source = scaled.rect()
            source.setX(max(0, (source.width() - image_rect.width()) // 2))
            source.setY(max(0, (source.height() - image_rect.height()) // 2))
            source.setWidth(min(source.width(), image_rect.width()))
            source.setHeight(min(source.height(), image_rect.height()))
            painter.drawImage(image_rect, scaled, source)
        else:
            painter.setBrush(QColor(self.theme_colors["window"]))
            painter.drawRect(image_rect)
            painter.setPen(QColor(self.theme_colors["muted"]))
            painter.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
            painter.drawText(image_rect, Qt.AlignmentFlag.AlignCenter, "▶")
        painter.restore()

        text_left = card.left() + 12
        text_width = card.width() - 24
        title_rect = card.adjusted(12, card.height() - 112, -12, -62)
        painter.setPen(QColor(self.theme_colors["text"]))
        painter.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap,
            item.get("title") or "Untitled",
        )

        is_kinocheck = item.get("provider") == services.KINO_CHECK_SOURCE
        if not is_kinocheck:
            creator = item.get("creator") or item.get("source") or "Online media"
            painter.setPen(QColor(self.theme_colors["secondary_text"]))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(
                text_left,
                card.bottom() - 43,
                text_width,
                18,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                creator,
            )

        duration = item.get("duration_seconds")
        if duration is None:
            duration = item.get("duration")
        duration_text = services.MediaServices.format_duration(duration)
        if not duration_text:
            duration_text = item.get("duration_label", "")
        if duration_text:
            painter.setPen(QColor(self.theme_colors["duration_text"]))
            painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            painter.drawText(
                text_left,
                card.bottom() - 24,
                text_width,
                20,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                duration_text,
            )
        painter.restore()

    def sizeHint(self, option, index):
        return option.widget.gridSize() if option.widget else QSize(340, HOME_CARD_HEIGHT)


class HomeFeedSkeletonWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.colors = {
            "placeholder": "#30343c",
            "bar": "#383d47",
        }
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

    def set_theme(self, theme_colors):
        self.colors = {
            "placeholder": theme_colors["hover"],
            "bar": theme_colors["border"],
        }
        self.update()

    @staticmethod
    def paint_card(painter, card, placeholder, bar_color):
        thumbnail_width = max(1, card.width() - 20)
        thumbnail_height = min(
            round(thumbnail_width * 9 / 16),
            max(1, card.height() - 80),
        )
        thumbnail = QRect(
            card.left() + 10,
            card.top() + 10,
            thumbnail_width,
            thumbnail_height,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(placeholder)
        painter.drawRoundedRect(thumbnail, 10, 10)

        avatar_size = min(48, max(32, card.width() // 6))
        avatar = QRect(
            thumbnail.left(),
            thumbnail.bottom() + 18,
            avatar_size,
            avatar_size,
        )
        painter.drawEllipse(avatar)

        text_left = avatar.right() + 18
        text_width = max(1, thumbnail.right() - text_left)
        painter.setBrush(bar_color)
        painter.drawRoundedRect(
            text_left,
            avatar.top() + 5,
            round(text_width * 0.8),
            14,
            4,
            4,
        )
        painter.drawRoundedRect(
            text_left,
            avatar.top() + 28,
            round(text_width * 0.52),
            12,
            4,
            4,
        )

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        placeholder = QColor(self.colors["placeholder"])
        bar_color = QColor(self.colors["bar"])
        width = max(1, self.width())
        columns = max(1, min(6, width // HOME_MIN_CARD_WIDTH))
        cell_width = width // columns
        rows = max(1, math.ceil(self.height() / HOME_CARD_HEIGHT))

        for row in range(rows):
            top = row * HOME_CARD_HEIGHT
            for column in range(columns):
                card = QRect(
                    column * cell_width + 8,
                    top + 8,
                    max(1, cell_width - 16),
                    HOME_CARD_HEIGHT - 16,
                )
                self.paint_card(painter, card, placeholder, bar_color)
        painter.end()


class VideoLibraryCardDelegate(QStyledItemDelegate):
    TitleRole = Qt.ItemDataRole.UserRole + 1
    DurationRole = Qt.ItemDataRole.UserRole + 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.colors = {
            "surface": "#292b30",
            "border": "#444851",
            "window": "#17181d",
            "text": "#f4f5f7",
            "muted": "#a1a8b3",
            "accent": "#f97316",
        }

    def set_theme(self, colors):
        self.colors = {
            "surface": colors["surface"],
            "border": colors["border"],
            "window": colors["window"],
            "text": colors["text"],
            "muted": colors["muted"],
            "accent": colors["accent"],
        }

    def paint(self, painter, option, index):
        card = option.rect.adjusted(5, 5, -5, -5)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(
            QPen(
                QColor(self.colors["accent"] if selected else self.colors["border"]),
                2 if selected else 1,
            )
        )
        painter.setBrush(QColor(self.colors["surface"]))
        painter.drawRoundedRect(card, 9, 9)

        image_rect = card.adjusted(7, 7, -7, -68)
        clip = QPainterPath()
        clip.addRoundedRect(image_rect, 6, 6)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(image_rect, QColor(self.colors["window"]))
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            pixmap = icon.pixmap(image_rect.size())
            painter.drawPixmap(image_rect, pixmap)
        else:
            painter.setPen(QColor(self.colors["muted"]))
            painter.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
            painter.drawText(
                image_rect,
                Qt.AlignmentFlag.AlignCenter,
                "▶",
            )
        if selected or hovered:
            checkbox = self.selection_checkbox_rect(option.rect)
            painter.setPen(
                QPen(
                    QColor(self.colors["accent"] if selected else "#f4f5f7"),
                    1.5,
                )
            )
            painter.setBrush(
                QColor(self.colors["accent"] if selected else "#17181d")
            )
            painter.drawRoundedRect(checkbox, 4, 4)
            if selected:
                painter.setPen(
                    QPen(
                        QColor("#ffffff"),
                        2,
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin,
                    )
                )
                painter.drawLine(
                    checkbox.left() + 6,
                    checkbox.top() + 12,
                    checkbox.left() + 10,
                    checkbox.top() + 16,
                )
                painter.drawLine(
                    checkbox.left() + 10,
                    checkbox.top() + 16,
                    checkbox.left() + 18,
                    checkbox.top() + 7,
                )
        painter.restore()

        if hovered:
            play_button = self.play_button_rect(option.rect)
            more_button = self.more_button_rect(option.rect)
            painter.setPen(QPen(QColor("#f4f5f7"), 1))
            painter.setBrush(QColor(23, 24, 29, 220))
            painter.drawEllipse(play_button)
            painter.drawEllipse(more_button)
            play_icon = QPainterPath()
            play_icon.moveTo(
                play_button.left() + 11,
                play_button.top() + 8,
            )
            play_icon.lineTo(
                play_button.left() + 19,
                play_button.top() + 14,
            )
            play_icon.lineTo(
                play_button.left() + 11,
                play_button.top() + 20,
            )
            play_icon.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#f4f5f7"))
            painter.drawPath(play_icon)
            for offset in (9, 14, 19):
                painter.drawEllipse(
                    more_button.left() + offset,
                    more_button.top() + 13,
                    2,
                    2,
                )

        title_rect = card.adjusted(9, card.height() - 57, -9, -27)
        painter.setPen(QColor(self.colors["text"]))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            | Qt.TextFlag.TextWordWrap,
            str(index.data(self.TitleRole) or index.data()),
        )
        painter.setPen(QColor(self.colors["muted"]))
        painter.setFont(QFont("Segoe UI", 9))
        painter.drawText(
            card.adjusted(9, card.height() - 27, -9, -7),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(index.data(self.DurationRole) or ""),
        )
        painter.restore()

    def sizeHint(self, option, _index):
        return option.widget.gridSize() if option.widget else QSize(238, 198)

    @staticmethod
    def selection_checkbox_rect(item_rect):
        card = item_rect.adjusted(5, 5, -5, -5)
        image_rect = card.adjusted(7, 7, -7, -68)
        return QRect(image_rect.left() + 8, image_rect.top() + 8, 24, 24)

    @staticmethod
    def play_button_rect(item_rect):
        card = item_rect.adjusted(5, 5, -5, -5)
        image_rect = card.adjusted(7, 7, -7, -68)
        return QRect(image_rect.left() + 8, image_rect.bottom() - 35, 28, 28)

    @staticmethod
    def more_button_rect(item_rect):
        card = item_rect.adjusted(5, 5, -5, -5)
        image_rect = card.adjusted(7, 7, -7, -68)
        return QRect(image_rect.right() - 35, image_rect.bottom() - 35, 28, 28)


class SmoothScrollMixin:
    def init_smooth_scrolling(self):
        if isinstance(self, QAbstractItemView):
            self.setVerticalScrollMode(
                QAbstractItemView.ScrollMode.ScrollPerPixel
            )
        self.scroll_animation = QPropertyAnimation(
            self.verticalScrollBar(),
            b"value",
            self,
        )
        self.scroll_animation.setDuration(200)
        self.scroll_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.scroll_target_value = self.verticalScrollBar().value()
        self.scroll_animation.finished.connect(self.sync_scroll_target)
        self.verticalScrollBar().sliderPressed.connect(
            self.cancel_scroll_animation
        )

    def wheelEvent(self, event):
        pixel_delta = event.pixelDelta().y()
        angle_delta = event.angleDelta().y()
        if pixel_delta:
            scroll_delta = -pixel_delta
        elif angle_delta:
            scroll_delta = round(
                -angle_delta / 120 * SMOOTH_WHEEL_STEP_PIXELS
            )
        else:
            super().wheelEvent(event)
            return

        scrollbar = self.verticalScrollBar()
        if self.scroll_animation.state() == QAbstractAnimation.State.Running:
            base_value = self.scroll_target_value
        else:
            base_value = scrollbar.value()
        target_value = min(
            scrollbar.maximum(),
            max(scrollbar.minimum(), base_value + scroll_delta),
        )
        if target_value == scrollbar.value():
            event.accept()
            return

        self.scroll_animation.stop()
        self.scroll_animation.setStartValue(scrollbar.value())
        self.scroll_animation.setEndValue(target_value)
        self.scroll_target_value = target_value
        self.scroll_animation.start()
        event.accept()

    def sync_scroll_target(self):
        self.scroll_target_value = self.verticalScrollBar().value()

    def cancel_scroll_animation(self):
        self.scroll_animation.stop()
        self.sync_scroll_target()


class SmoothScrollListWidget(SmoothScrollMixin, QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_smooth_scrolling()


class SmoothScrollArea(SmoothScrollMixin, QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_smooth_scrolling()


class VideoLibraryList(SmoothScrollMixin, QListWidget):
    itemPlayRequested = Signal(object)
    itemMoreRequested = Signal(QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_smooth_scrolling()
        self.overlay_mouse_press_handled = False
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def mousePressEvent(self, event):
        self.overlay_mouse_press_handled = False
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            item = self.itemAt(position)
            if item is not None:
                item_rect = self.visualItemRect(item)
                checkbox = VideoLibraryCardDelegate.selection_checkbox_rect(
                    item_rect
                )
                if checkbox.contains(position):
                    item.setSelected(not item.isSelected())
                    self.overlay_mouse_press_handled = True
                    event.accept()
                    return
                if VideoLibraryCardDelegate.play_button_rect(
                    item_rect
                ).contains(position):
                    self.itemPlayRequested.emit(item)
                    self.overlay_mouse_press_handled = True
                    event.accept()
                    return
                if VideoLibraryCardDelegate.more_button_rect(
                    item_rect
                ).contains(position):
                    self.itemMoreRequested.emit(position)
                    self.overlay_mouse_press_handled = True
                    event.accept()
                    return
                self.itemPlayRequested.emit(item)
                self.overlay_mouse_press_handled = True
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.overlay_mouse_press_handled:
            self.overlay_mouse_press_handled = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


class VideoLibraryFolderCard(QPushButton):
    def __init__(self, folder, count, icon_color, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.setObjectName("videoFolderCard")
        self.setFixedSize(184, 156)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip(folder)
        self.setAccessibleName(f"Browse video folder {Path(folder).name}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.cover = QLabel()
        self.cover.setObjectName("videoFolderCardCover")
        self.cover.setFixedSize(182, 100)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setPixmap(create_video_folder_icon(38, icon_color))
        self.cover.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        layout.addWidget(self.cover)
        self.title_label = QLabel(Path(folder).name or folder)
        self.title_label.setObjectName("videoFolderCardTitle")
        self.title_label.setMaximumHeight(24)
        self.title_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        layout.addWidget(self.title_label)
        self.count_label = QLabel(
            f"{count} item" if count == 1 else f"{count} items"
        )
        self.count_label.setObjectName("videoFolderCardCount")
        self.count_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        layout.addWidget(self.count_label)

        self.selection_checkbox = SelectionCheckBox(self)
        self.selection_checkbox.setObjectName(
            "videoFolderSelectCheckbox"
        )
        self.selection_checkbox.setAccessibleName(
            f"Select folder {Path(folder).name}"
        )
        self.selection_checkbox.move(9, 8)
        self.selection_checkbox.hide()
        self.play_button = QPushButton("▷", self)
        self.play_button.setObjectName("videoFolderOverlayButton")
        self.play_button.setFixedSize(28, 28)
        self.play_button.setToolTip(f"Play videos in {Path(folder).name}")
        self.play_button.move(8, 66)
        self.play_button.hide()
        self.more_button = QPushButton("⋯", self)
        self.more_button.setObjectName("videoFolderOverlayButton")
        self.more_button.setFixedSize(28, 28)
        self.more_button.setToolTip(f"More options for {Path(folder).name}")
        self.more_button.move(147, 66)
        self.more_button.hide()

    def enterEvent(self, event):
        self.selection_checkbox.show()
        self.play_button.show()
        self.more_button.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.selection_checkbox.isChecked():
            self.selection_checkbox.hide()
        self.play_button.hide()
        self.more_button.hide()
        super().leaveEvent(event)


class VideoGridView(SmoothScrollMixin, QListView):
    viewport_resized = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.SinglePass)
        self.setSpacing(0)
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.init_smooth_scrolling()
        self.set_theme({
            "window": "#17181d",
            "scrollbar": "#424650",
        })

    def set_theme(self, theme_colors):
        self.setStyleSheet(
            "QListView { background: "
            f"{theme_colors['window']}; border: 0; outline: 0; }}"
            "QListView::item { border: 0; }"
            "QScrollBar:vertical { width: 9px; background: "
            f"{theme_colors['window']}; }}"
            "QScrollBar::handle:vertical { background: "
            f"{theme_colors['scrollbar']}; border-radius: 4px; "
            "min-height: 28px; }"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport_resized.emit()

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        cursor = (
            Qt.CursorShape.PointingHandCursor
            if (
                index.isValid()
                and not index.data(HomeFeedModel.SkeletonRole)
            )
            else Qt.CursorShape.ArrowCursor
        )
        viewport = self.viewport()
        if viewport.cursor().shape() != cursor:
            viewport.setCursor(cursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.viewport().unsetCursor()
        super().leaveEvent(event)


class MusicArtistGridContent(QWidget):
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


class LibraryFilterComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(
            QPen(
                self.palette().color(QPalette.ColorRole.Text),
                1.7,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        center_x = self.width() - 10
        center_y = self.height() // 2
        painter.drawLine(center_x - 3, center_y - 1, center_x, center_y + 2)
        painter.drawLine(center_x, center_y + 2, center_x + 3, center_y - 1)


class MusicArtistCard(QPushButton):
    def __init__(self, artist, parent=None):
        super().__init__(parent)
        self.artist = artist
        self.setObjectName("musicArtistCard")
        self.setFixedSize(184, 210)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.avatar = QWidget(self)
        self.avatar.setFixedSize(160, 160)
        avatar_label = QLabel(self.avatar)
        avatar_label.setPixmap(create_artist_avatar(160))
        avatar_label.setFixedSize(160, 160)
        avatar_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self.play_button = QPushButton("▶", self.avatar)
        self.play_button.setObjectName("musicArtistPlayButton")
        self.play_button.setFixedSize(36, 36)
        self.play_button.move(41, 106)
        self.play_button.setToolTip(f"Play {artist}")
        self.play_button.hide()
        self.more_button = QPushButton("⋯", self.avatar)
        self.more_button.setObjectName("musicArtistMoreButton")
        self.more_button.setFixedSize(36, 36)
        self.more_button.move(83, 106)
        self.more_button.setToolTip(f"More options for {artist}")
        self.more_button.hide()
        layout.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignCenter)

        self.artist_label = QLabel(artist)
        self.artist_label.setObjectName("musicArtistName")
        self.artist_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artist_label.setWordWrap(True)
        self.artist_label.setToolTip(artist)
        self.artist_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        layout.addWidget(self.artist_label)

    def enterEvent(self, event):
        self.play_button.show()
        self.more_button.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.play_button.hide()
        self.more_button.hide()
        super().leaveEvent(event)


class MusicAlbumCard(QPushButton):
    def __init__(self, album, parent=None):
        super().__init__(parent)
        self.album = album
        self.setObjectName("playlistCard")
        self.setFixedSize(220, 286)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(album)
        self.setAccessibleName(f"Open album {album}")


class PlaylistTrackList(QListWidget):
    items_reordered = Signal()

    def start_internal_drag(self, item, global_position):
        if self.row(item) < 0:
            return
        self.setCurrentItem(item)
        item.setSelected(True)
        mime_data = self.mimeData([item])
        if mime_data is None:
            return
        row = self.itemWidget(item)
        if row is None:
            return
        drag = QDrag(self)
        drag.setMimeData(mime_data)
        drag.setPixmap(row.grab())
        drag.setHotSpot(row.mapFromGlobal(global_position))
        drag.exec(Qt.DropAction.MoveAction)

    def dropEvent(self, event):
        super().dropEvent(event)
        if event.isAccepted():
            self.items_reordered.emit()


class PlaylistTrackDragFilter(QObject):
    def __init__(self, track_list, item, parent=None):
        super().__init__(parent)
        self.track_list = track_list
        self.item = item
        self.press_position = None

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self.press_position = event.globalPosition().toPoint()
        elif event.type() == QEvent.Type.MouseMove:
            if (
                self.press_position is not None
                and event.buttons() & Qt.MouseButton.LeftButton
            ):
                position = event.globalPosition().toPoint()
                distance = (
                    position - self.press_position
                ).manhattanLength()
                if distance >= QApplication.startDragDistance():
                    self.press_position = None
                    self.track_list.start_internal_drag(
                        self.item,
                        position,
                    )
                    return True
        elif event.type() == QEvent.Type.MouseButtonRelease:
            self.press_position = None
        return False


class LoadingSpinner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.angle = 0
        self.accent_color = "#ff8c35"
        self.setFixedSize(22, 22)
        self.setAccessibleName("Playback is preparing")
        self.setToolTip("Preparing playback")
        self.timer = QTimer(self)
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.rotate)
        self.hide()

    def set_loading(self, loading):
        if loading:
            self.show()
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
            self.hide()

    def rotate(self):
        self.angle = (self.angle + 24) % 360
        self.update()

    def set_accent_color(self, color):
        self.accent_color = color
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(
            QColor(self.accent_color),
            2.5,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
        ))
        painter.drawArc(
            self.rect().adjusted(4, 4, -4, -4),
            self.angle * 16,
            270 * 16,
        )


class HomeWindow(QMainWindow):
    PlaylistSelectionRole = Qt.ItemDataRole.UserRole + 1

    def __init__(self):
        super().__init__()
        self.windows_taskbar_thumbnail_toolbar = (
            WindowsTaskbarThumbnailToolbar()
        )
        self.windows_taskbar_thumbnail_retries = 0
        self.windows_taskbar_ready = False
        self.windows_taskbar_event_filter = None
        if (
            sys.platform == "win32"
            and QApplication.platformName().casefold() != "offscreen"
        ):
            self.windows_taskbar_event_filter = (
                TaskbarButtonCreatedEventFilter(
                    self.windows_taskbar_thumbnail_toolbar
                    .taskbar_button_created_message,
                    lambda: int(self.winId()),
                    self.handle_windows_taskbar_button_created,
                )
            )
            QApplication.instance().installNativeEventFilter(
                self.windows_taskbar_event_filter
            )
        self.setWindowTitle("KielPlay")
        self.resize(1280, 820)
        self.setMinimumSize(900, 600)
        self.settings_load_warning = ""
        try:
            stored_settings = json.loads(
                Path(services.SETTINGS_FILE).read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            stored_settings = {}
        except (OSError, json.JSONDecodeError) as error:
            stored_settings = {}
            self.settings_load_warning = (
                f"Couldn't read saved settings; defaults are being used: {error}"
            )
        if not isinstance(stored_settings, dict):
            self.settings_load_warning = (
                "Saved settings data is invalid; defaults are being used."
            )
        self.settings = (
            stored_settings if isinstance(stored_settings, dict) else {}
        )
        self.sidebar_visible = self.settings.get("sidebar_visible", True) is not False
        self.remember_recent_media = bool(
            self.settings.get("remember_recent_media", True)
        )
        self.lookup_missing_music_art_online = bool(
            self.settings.get("lookup_missing_music_art_online", False)
        )
        self.history_load_warning = ""
        try:
            stored_history = json.loads(
                Path(services.HISTORY_FILE).read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            stored_history = []
        except (OSError, json.JSONDecodeError) as error:
            stored_history = []
            self.history_load_warning = (
                f"Couldn't read recent activity: {error}"
            )
        if not isinstance(stored_history, list):
            stored_history = []
            self.history_load_warning = (
                "Saved recent activity data is invalid."
            )
        self.history = [
            item for item in stored_history if isinstance(item, dict)
        ]
        if len(self.history) != len(stored_history) and not self.history_load_warning:
            self.history_load_warning = (
                "Some invalid recent activity entries were skipped."
            )
        appearance = self.settings.get("appearance_mode", "System")
        self.appearance_mode_preference = (
            appearance if appearance in ("System", "Light", "Dark") else "System"
        )
        accent = self.settings.get("accent_color", "KielTech Blue")
        self.accent_color_preference = (
            accent
            if isinstance(accent, str) and accent in services.ACCENT_PALETTES
            else "KielTech Blue"
        )
        saved_download_folder = self.settings.get("download_folder")
        self.download_folder = (
            Path(saved_download_folder).expanduser()
            if isinstance(saved_download_folder, str) and saved_download_folder.strip()
            else Path(services.DOWNLOAD_DIR)
        )
        self.video_library_locations = self.load_library_locations("video")
        self.music_library_locations = self.load_library_locations("music")
        self.request_id = 0
        self.offset = 0
        self.active_label = "All"
        self.active_query = "trending videos"
        self.loading = False
        self.has_more = True
        self.page_retry_count = 0
        self.page_cursors = {}
        self.seen_items = set()
        self.requested_thumbnails = set()
        self.requested_duration_items = set()
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(8)
        self.video_metadata_pool = QThreadPool(self)
        self.video_metadata_pool.setMaxThreadCount(2)
        self.model = HomeFeedModel(self)
        self.download_pool = QThreadPool(self)
        self.download_pool.setMaxThreadCount(2)
        stored_playlists = services.load_json(services.PLAYLIST_FILE, {})
        self.playlists_load_warning = (
            "Saved playlists data is invalid; showing an empty library."
            if not isinstance(stored_playlists, dict)
            else ""
        )
        self.playlists = stored_playlists if isinstance(stored_playlists, dict) else {}
        self.current_playlist_name = None
        self.playlist_sort_mode = "Recently added"
        self.download_fetch_request_id = 0

        self.current_download_url = ""
        self.current_download_title = ""
        self.current_download_formats = []
        self.download_jobs_queue = []
        self.download_job_items = {}
        self.download_job_labels = {}
        self.download_job_pause_buttons = {}
        self.download_job_delete_buttons = {}
        self.download_deleting_jobs = set()
        self.download_job_id = 0
        self.active_download_job = None
        self.active_download_worker = None
        self.downloaded_scan_id = 0
        self.video_library_scan_id = 0
        self.video_library_folder_filter = ""
        self.music_library_scan_id = 0
        self.video_library_entries = []
        self.video_library_metadata = {}
        self.video_metadata_pending = set()
        self.video_metadata_signals = {}
        self.video_library_items = {}
        self.video_checked_paths = set()
        self.playback_items = []
        self.playback_index = -1
        self.playback_speed = 1.0
        stored_equalizer_bands = self.settings.get("audio_equalizer_bands")
        if (
            isinstance(stored_equalizer_bands, list)
            and len(stored_equalizer_bands) == AUDIO_EQUALIZER_BAND_COUNT
        ):
            self.audio_equalizer_bands = [
                max(-20.0, min(20.0, float(value)))
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                else 0.0
                for value in stored_equalizer_bands
            ]
        else:
            self.audio_equalizer_bands = [0.0] * AUDIO_EQUALIZER_BAND_COUNT
        stored_preamp = self.settings.get("audio_equalizer_preamp", 0.0)
        self.audio_equalizer_preamp = (
            max(-20.0, min(20.0, float(stored_preamp)))
            if isinstance(stored_preamp, (int, float))
            and not isinstance(stored_preamp, bool)
            else 0.0
        )
        self.audio_equalizer_enabled = bool(
            self.settings.get("audio_equalizer_enabled", False)
        )
        self.audio_equalizer_preset = str(
            self.settings.get("audio_equalizer_preset", "Custom")
        )
        self.audio_equalizer_handle = None
        self.shuffle_enabled = False
        self.repeat_mode = "off"
        self.video_rotation = 0
        self.zoom_to_fill = False
        self.video_enhancements_enabled = False
        self.video_enhancement_values = {
            "brightness": 1.0,
            "contrast": 1.0,
            "saturation": 1.0,
            "hue": 0.0,
        }
        self.pending_video_restore = None
        self.playback_end_handled = False
        self.playback_request_id = 0
        self.current_video_item = None
        self.restored_music_pending = False
        self.player_artwork_request_id = 0
        self.player_artwork_error = None
        self.music_artwork_signals = {}
        self.vlc_instance = None
        self.vlc_player = None
        self.vlc_frame_renderer = None
        self.vlc_frame_bridge = None
        self.playback_workers = {}
        self.youtube_process = None
        self.youtube_output_buffer = bytearray()
        self.youtube_ready = False
        self.current_duration_seconds = 0.0
        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(500)
        self.playback_timer.timeout.connect(self.update_playback_progress)

        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.root_layout = root_layout
        main_layout = QHBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.main_layout = main_layout
        self.sidebar = self.build_sidebar()
        self.sidebar.setParent(root)
        self.refresh_playlist_sidebar()
        main_layout.addWidget(self.sidebar)
        self.sidebar.setVisible(self.sidebar_visible)

        self.home_page = QWidget()
        content_layout = QVBoxLayout(self.home_page)
        content_layout.setContentsMargins(26, 22, 24, 16)
        content_layout.setSpacing(16)
        header = QHBoxLayout()
        title = QLabel("Home")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search movies, videos, and music")
        self.search.returnPressed.connect(self.search_feed)
        self.search.setMaximumWidth(640)
        self.search.setMinimumWidth(320)
        header.addWidget(self.search, 1)
        self.search.setVisible(HOME_FEED_ENABLED)
        content_layout.addLayout(header)

        self.category_row = QHBoxLayout()
        self.category_row.setSpacing(8)
        self.category_buttons = {}
        for category in HOME_CATEGORIES:
            button = QPushButton(category)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, selected=category: self.select_category(selected)
            )
            self.category_buttons[category] = button
            self.category_row.addWidget(button)
            button.setVisible(HOME_FEED_ENABLED)
        self.category_buttons["All"].setChecked(True)
        self.category_container = QWidget()
        self.category_container.setLayout(self.category_row)
        self.category_container.setVisible(HOME_FEED_ENABLED)
        content_layout.addWidget(self.category_container)

        self.status = QLabel()
        self.status.setObjectName("muted")
        content_layout.addWidget(self.status)
        self.status.hide()

        self.view = VideoGridView()
        self.view.setModel(self.model)
        self.video_delegate = VideoCardDelegate(self.view)
        self.view.setItemDelegate(self.video_delegate)
        self.view.clicked.connect(self.open_video)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(
            self.show_home_context_menu
        )
        self.view.viewport_resized.connect(self.update_grid_size)
        self.view.verticalScrollBar().valueChanged.connect(self.check_scroll)
        self.home_feed_stack = QStackedWidget()
        self.home_feed_stack.addWidget(self.view)
        self.home_feed_skeleton = HomeFeedSkeletonWidget()
        self.home_feed_stack.addWidget(self.home_feed_skeleton)
        self.home_empty_page = self.build_home_empty_page()
        self.home_feed_stack.addWidget(self.home_empty_page)
        self.home_under_construction_page = (
            self.build_home_under_construction_page()
        )
        self.home_feed_stack.addWidget(self.home_under_construction_page)
        self.home_feed_stack.setCurrentWidget(
            self.home_feed_skeleton
            if HOME_FEED_ENABLED
            else self.home_under_construction_page
        )
        content_layout.addWidget(self.home_feed_stack, 1)

        self.content_stack = QStackedWidget()
        self.content_stack.addWidget(self.home_page)
        self.player_page = self.build_player_page()
        self.content_stack.addWidget(self.player_page)
        self.downloader_page = self.build_downloader_page()
        self.content_stack.addWidget(self.downloader_page)
        self.video_library_page = self.build_video_library_page()
        self.content_stack.addWidget(self.video_library_page)
        self.music_library_page = self.build_music_library_page()
        self.content_stack.addWidget(self.music_library_page)
        self.downloaded_page = self.build_downloaded_page()
        self.content_stack.addWidget(self.downloaded_page)
        self.history_page = self.build_history_page()
        self.content_stack.addWidget(self.history_page)
        self.play_queue_page = self.build_play_queue_page()
        self.content_stack.addWidget(self.play_queue_page)
        self.playlists_page = self.build_playlists_page()
        self.content_stack.addWidget(self.playlists_page)
        self.settings_page = self.build_settings_page()
        self.content_stack.addWidget(self.settings_page)
        self.content_stack.setParent(root)
        main_layout.addWidget(self.content_stack, 1)
        self.app_toolbar = self.build_app_toolbar()
        root_layout.addWidget(self.app_toolbar)
        root_layout.addLayout(main_layout, 1)
        self.player_bar = self.build_player_bar()
        root_layout.addWidget(self.player_bar)
        self.setCentralWidget(root)
        self.set_active_page_label(
            "Home" if HOME_FEED_ENABLED else "Video Library"
        )
        self.immersive_player_active = False
        self.was_maximized_before_immersive = False
        self.was_fullscreen_before_immersive = False
        self.mini_player_active = False
        self.mini_player_restore_state = None
        self.immersive_player_bar_height = 0
        self.player_controls_hidden = False
        self.player_controls_timer = QTimer(self)
        self.player_controls_timer.setSingleShot(True)
        self.player_controls_timer.setInterval(3000)
        self.player_controls_timer.timeout.connect(
            self.hide_player_controls
        )
        self.player_surface_click_timer = QTimer(self)
        self.player_surface_click_timer.setSingleShot(True)
        self.player_surface_click_timer.setInterval(
            QApplication.doubleClickInterval()
        )
        self.player_surface_click_timer.timeout.connect(
            self.handle_player_surface_click
        )
        self.player_surface_click_release_suppressed = False
        self.player_video_preview_timer = QTimer(self)
        self.player_video_preview_timer.setInterval(1000)
        self.player_video_preview_timer.timeout.connect(
            self.update_player_video_preview
        )
        self.player_gesture_overlay_timer = QTimer(self)
        self.player_gesture_overlay_timer.setSingleShot(True)
        self.player_gesture_overlay_timer.setInterval(850)
        self.player_gesture_overlay_timer.timeout.connect(
            self.player_gesture_overlay.hide
        )
        self.player_pointer_watch_timer = QTimer(self)
        self.player_pointer_watch_timer.setInterval(80)
        self.player_pointer_watch_timer.timeout.connect(
            self.check_player_pointer_activity
        )
        self.player_pointer_last_position = None
        self.player_controls_animation = QPropertyAnimation(
            self.player_bar,
            b"pos",
            self,
        )
        self.player_controls_animation.setDuration(240)
        self.player_controls_animation.setEasingCurve(
            QEasingCurve.Type.OutCubic
        )
        self.player_controls_animation.finished.connect(
            self.finish_player_controls_animation
        )
        self.install_player_activity_filters()
        self.apply_theme()
        self.bind_player_shortcuts()
        self.bind_navigation_shortcuts()
        QTimer.singleShot(0, self.update_grid_size)
        if HOME_FEED_ENABLED:
            QTimer.singleShot(0, self.start_feed)
        else:
            QTimer.singleShot(0, self.show_video_library)
        QTimer.singleShot(0, self.refresh_downloaded_media)
        QTimer.singleShot(0, self.restore_last_music_playback)

    def build_home_under_construction_page(self):
        page = QWidget()
        page.setObjectName("homeUnderConstructionPage")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(24, 16, 24, 16)
        page_layout.addStretch(1)

        panel = QFrame()
        panel.setObjectName("offlineState")
        panel.setMaximumWidth(820)
        panel.setMinimumWidth(560)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(32, 28, 32, 28)
        panel_layout.setSpacing(12)
        panel_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon = QLabel()
        icon.setPixmap(create_round_app_icon(96))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel_layout.addWidget(icon)

        self.home_under_construction_heading = QLabel(
            "Home is under construction"
        )
        self.home_under_construction_heading.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.home_under_construction_heading.setStyleSheet(
            "font-size: 24px; font-weight: 800;"
        )
        panel_layout.addWidget(self.home_under_construction_heading)

        message = QLabel(
            "We’re preparing the Home feed to connect to the KielPlay video "
            "site. For now, your downloads and local libraries are ready to use."
        )
        message.setObjectName("muted")
        message.setWordWrap(True)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message.setMaximumWidth(560)
        panel_layout.addWidget(message)

        shortcuts = QHBoxLayout()
        shortcuts.setSpacing(12)
        for label, action in (
            ("Downloads", self.show_downloaded),
            ("Video Library", self.show_video_library),
            ("Music Library", self.show_music_library),
        ):
            button = QPushButton(label)
            button.setMinimumWidth(0)
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
            button.setFixedHeight(40)
            button.clicked.connect(
                lambda checked=False, callback=action: callback()
            )
            shortcuts.addWidget(button)
        panel_layout.addLayout(shortcuts)

        page_layout.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
        page_layout.addStretch(1)
        return page

    def build_home_empty_page(self):
        page = QScrollArea()
        page.setObjectName("homeEmptyScrollArea")
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.setWidgetResizable(True)
        page.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        content = QWidget()
        page_layout = QVBoxLayout(content)
        page_layout.setContentsMargins(24, 16, 24, 16)
        page_layout.addStretch(1)

        panel = QFrame()
        panel.setObjectName("offlineState")
        panel.setMaximumWidth(820)
        panel.setMinimumWidth(560)
        panel.setMinimumHeight(0)
        panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(32, 28, 32, 28)
        panel_layout.setSpacing(10)
        panel_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon = QLabel()
        icon.setPixmap(create_round_app_icon(96))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel_layout.addWidget(icon)

        self.home_empty_heading = QLabel()
        self.home_empty_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.home_empty_heading.setStyleSheet(
            "font-size: 24px; font-weight: 800;"
        )
        panel_layout.addWidget(self.home_empty_heading)

        self.home_empty_message = QLabel()
        self.home_empty_message.setObjectName("muted")
        self.home_empty_message.setWordWrap(True)
        self.home_empty_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.home_empty_message.setMaximumWidth(520)
        panel_layout.addWidget(self.home_empty_message)

        self.home_retry_button = QPushButton("Try again")
        self.home_retry_button.setObjectName("primaryButton")
        self.home_retry_button.setFixedHeight(42)
        self.home_retry_button.setMinimumWidth(132)
        self.home_retry_button.clicked.connect(lambda: self.start_feed())
        panel_layout.addWidget(
            self.home_retry_button,
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )

        shortcuts = QHBoxLayout()
        shortcuts.setSpacing(12)
        self.home_downloaded_button = QPushButton("Downloaded")
        self.home_downloaded_button.setMinimumWidth(0)
        self.home_downloaded_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.home_downloaded_button.setFixedHeight(40)
        self.home_downloaded_button.clicked.connect(
            lambda: self.show_downloaded()
        )
        shortcuts.addWidget(self.home_downloaded_button)
        self.home_video_library_button = QPushButton("Video Library")
        self.home_video_library_button.setMinimumWidth(0)
        self.home_video_library_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.home_video_library_button.setFixedHeight(40)
        self.home_video_library_button.clicked.connect(
            lambda: self.show_video_library()
        )
        shortcuts.addWidget(self.home_video_library_button)
        self.home_music_library_button = QPushButton("Music Library")
        self.home_music_library_button.setMinimumWidth(0)
        self.home_music_library_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.home_music_library_button.setFixedHeight(40)
        self.home_music_library_button.clicked.connect(
            lambda: self.show_music_library()
        )
        shortcuts.addWidget(self.home_music_library_button)
        panel_layout.addLayout(shortcuts)

        local_hint = QLabel(
            "Your downloads and local libraries are available without a connection."
        )
        local_hint.setObjectName("muted")
        local_hint.setWordWrap(True)
        local_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        local_hint.setMaximumWidth(520)
        panel_layout.addWidget(local_hint)

        page_layout.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
        page_layout.addStretch(1)
        content.setMinimumHeight(page_layout.sizeHint().height())
        page.setWidget(content)
        return page

    def show_home_empty_state(self, offline):
        if offline:
            self.home_empty_heading.setText("Can't reach the video feed")
            self.home_empty_message.setText(
                "Check your internet connection, then try again."
            )
        else:
            self.home_empty_heading.setText("No videos found")
            self.home_empty_message.setText(
                "There’s nothing to show for this category right now. Try "
                "another category or refresh the feed."
            )
        self.home_feed_stack.setCurrentWidget(self.home_empty_page)

    def theme_colors(self):
        system_is_dark = (
            QApplication.palette()
            .color(QPalette.ColorRole.Window)
            .lightness()
            < 128
        )
        is_dark = (
            self.appearance_mode_preference == "Dark"
            or (
                self.appearance_mode_preference == "System"
                and system_is_dark
            )
        )
        accent, accent_hover, accent_highlight = services.ACCENT_PALETTES[
            self.accent_color_preference
        ]
        accent_color = QColor(accent)

        def linear_channel(value):
            return (
                value / 12.92
                if value <= 0.04045
                else ((value + 0.055) / 1.055) ** 2.4
            )

        luminance = (
            0.2126 * linear_channel(accent_color.redF())
            + 0.7152 * linear_channel(accent_color.greenF())
            + 0.0722 * linear_channel(accent_color.blueF())
        )
        dark_text_contrast = (luminance + 0.05) / 0.058
        white_text_contrast = 1.05 / (luminance + 0.05)
        accent_text = (
            "#17181d"
            if dark_text_contrast >= white_text_contrast
            else "#ffffff"
        )
        if is_dark:
            return {
                "window": "#17181d",
                "surface": "#202126",
                "input": "#20232a",
                "border": "#383d47",
                "text": "#f4f5f7",
                "secondary_text": "#d7dbe2",
                "muted": "#9aa2ad",
                "disabled": "#777e89",
                "hover": "#30343c",
                "scrollbar": "#424650",
                "error": "#ff8b8b",
                "player_surface": "#09090b",
                "accent": accent,
                "accent_hover": accent_hover,
                "accent_highlight": accent_highlight,
                "accent_text": accent_text,
                "card_text": "#f4f5f7",
                "card_secondary": "#a1a8b3",
                "card_duration": "#e5e7eb",
            }
        return {
            "window": "#f3f5f8",
            "surface": "#ffffff",
            "input": "#ffffff",
            "border": "#d4d9e1",
            "text": "#20242b",
            "secondary_text": "#354052",
            "muted": "#667085",
            "disabled": "#98a1af",
            "hover": "#e6eaf0",
            "scrollbar": "#aab2bf",
            "error": "#b42318",
            "player_surface": "#111318",
            "accent": accent,
            "accent_hover": accent_hover,
            "accent_highlight": accent_highlight,
            "accent_text": accent_text,
            "card_text": "#20242b",
            "card_secondary": "#667085",
            "card_duration": "#354052",
        }

    def apply_theme(self):
        colors = self.theme_colors()
        accent_color = QColor("#2B86BE")

        def blend_color(background, foreground, weight):
            return QColor(
                round(
                    background.red() * (1 - weight)
                    + foreground.red() * weight
                ),
                round(
                    background.green() * (1 - weight)
                    + foreground.green() * weight
                ),
                round(
                    background.blue() * (1 - weight)
                    + foreground.blue() * weight
                ),
            ).name()

        music_playing_background = blend_color(
            QColor(colors["surface"]),
            accent_color,
            0.12,
        )
        music_playing_border = blend_color(
            QColor(colors["border"]),
            accent_color,
            0.42,
        )
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(colors["window"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.Base, QColor(colors["input"]))
        palette.setColor(
            QPalette.ColorRole.AlternateBase, QColor(colors["surface"])
        )
        palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.Button, QColor(colors["surface"]))
        palette.setColor(
            QPalette.ColorRole.ButtonText, QColor(colors["secondary_text"])
        )
        palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["accent"]))
        palette.setColor(
            QPalette.ColorRole.HighlightedText,
            QColor(colors["accent_text"]),
        )
        self.setPalette(palette)
        self.setStyleSheet(
            "QMainWindow, QWidget { "
            f"background: {colors['window']}; color: {colors['text']}; }}"
            "QLabel#muted { "
            f"color: {colors['muted']}; }}"
            "QLabel#muted { background: transparent; }"
            "QLabel#settingsAutoSaveNote { "
            f"color: {colors['muted']}; }}"
            "QFrame#appToolbar { "
            f"background: {colors['surface']}; "
            f"border-bottom: 1px solid {colors['border']}; }}"
            "QFrame#sidebar, QFrame#playerBar { "
            f"background: {colors['surface']}; }}"
            "QFrame#playerBar { "
            f"border-top: 1px solid {colors['border']}; }}"
            "QPushButton#sidebarToggleButton { "
            f"background: {colors['surface']}; color: {colors['secondary_text']}; "
            f"border: 1px solid {colors['border']}; "
            "padding: 0; border-radius: 12px; }"
            "QPushButton#sidebarToggleButton:hover { "
            f"background: {colors['hover']}; border-color: {colors['accent']}; }}"
            "QPushButton#sidebarToggleButton:checked { "
            f"background: {colors['hover']}; border-color: {colors['accent']}; }}"
            "QPushButton#sidebarNavigationButton { "
            f"background: transparent; color: {colors['secondary_text']}; "
            "text-align: left; padding: 11px 12px; border-radius: 8px; "
            "font-size: 15px; font-weight: 600; }"
            "QPushButton#sidebarNavigationButton:hover { "
            f"background: {colors['hover']}; color: {colors['accent']}; "
            f"border: 1px solid {colors['border']}; "
            "padding: 10px 11px; }"
            "QPushButton#sidebarNavigationButton:checked { "
            f"background: {colors['hover']}; color: {colors['accent']}; "
            f"border-left: 3px solid {colors['accent']}; "
            "padding-left: 9px; font-weight: 700; }"
            "QPushButton#sidebarNavigationButton[navigationemphasis='true'] { "
            "font-size: 16px; font-weight: 800; }"
            "QToolButton#playlistSidebarExpandButton { "
            f"background: transparent; color: {colors['secondary_text']}; "
            f"border: 1px solid transparent; border-radius: 6px; "
            "padding: 8px; }"
            "QToolButton#playlistSidebarExpandButton:hover { "
            f"background: {colors['hover']}; color: {colors['accent']}; "
            f"border-color: {colors['border']}; }}"
            "QFrame#playerBar[overlay='true'] { "
            "background: rgba(15, 15, 15, 225); "
            "border-top: 1px solid rgba(255, 255, 255, 32); }"
            "QFrame#surfacePanel, QWidget#mediaRow, QFrame#mediaRow { "
            f"background: {colors['surface']}; border-radius: 10px; }}"
            "QFrame#downloadDestinationPanel, "
            "QFrame#queueEmptyState { "
            f"background: {colors['surface']}; "
            f"border: 1px solid {colors['border']}; border-radius: 12px; }}"
            "QLabel#downloadSectionTitle, QLabel#playQueueSectionTitle { "
            f"color: {colors['text']}; font-size: 17px; font-weight: 700; "
            "background: transparent; }"
            "QLabel#downloadQueueCount, QLabel#playQueueCount { "
            f"background: {colors['hover']}; color: {colors['accent']}; "
            "font-size: 12px; font-weight: 700; "
            "border-radius: 10px; padding: 5px 10px; }"
            "QLabel#queueEmptyHeading { "
            f"color: {colors['text']}; font-size: 20px; font-weight: 700; "
            "background: transparent; }"
            "QLabel#queueEmptyDescription { "
            f"color: {colors['muted']}; font-size: 14px; "
            "background: transparent; }"
            "QWidget#downloadProgressPanel { "
            f"background: {colors['surface']}; border-radius: 10px; }}"
            "QListWidget#playQueueList { "
            "background: transparent; border: 0; outline: 0; }"
            "QListWidget#playQueueList::item { "
            "background: transparent; border: 0; padding: 2px; }"
            "QWidget#playQueueCurrentRow, QFrame#playQueueCurrentRow { "
            f"background: {colors['accent']}; "
            f"border: 1px solid {colors['accent']}; border-radius: 10px; }}"
            "QWidget#playQueueCurrentRow QLabel#queueTrackNumber, "
            "QFrame#playQueueCurrentRow QLabel#queueTrackNumber, "
            "QWidget#playQueueCurrentRow QLabel#playQueueItemTitle, "
            "QFrame#playQueueCurrentRow QLabel#playQueueItemTitle, "
            "QWidget#playQueueCurrentRow QLabel#muted, "
            "QFrame#playQueueCurrentRow QLabel#muted { "
            f"color: {colors['accent_text']}; background: transparent; }}"
            "QLabel#queueTrackNumber { "
            f"color: {colors['accent']}; font-weight: 700; "
            "background: transparent; }"
            "QLabel#playQueueItemTitle { "
            f"color: {colors['text']}; font-weight: 700; "
            "background: transparent; }"
            "QLabel#downloadStatus { "
            f"color: {colors['muted']}; background: transparent; }}"
            "QListWidget#downloadQueueList::item { "
            f"background: {colors['surface']}; border: 0; "
            "border-radius: 8px; padding: 10px 12px; margin: 3px 2px; }"
            "QListWidget#downloadQueueList::item:selected { "
            f"background: {colors['hover']}; }}"
            "QLabel#downloadedCount { "
            f"color: {colors['accent']}; font-size: 14px; "
            "font-weight: 700; background: transparent; }"
            "QFrame#settingsRow { "
            f"background: {colors['surface']}; border-radius: 8px; }}"
            "QLabel#settingsIcon, QLabel#settingsRowTitle, "
            "QLabel#settingsRowDescription { background: transparent; }"
            "QWidget#settingsRowControls, "
            "QWidget#settingsLibraryFolderPanel { background: transparent; }"
            "QWidget#musicSelectionToolbar, "
            "QWidget#videoSelectionToolbar, "
            "QWidget#playlistSelectionToolbar { "
            f"background: {colors['surface']}; "
            f"border: 1px solid {colors['border']}; border-radius: 8px; }}"
            "QPushButton#selectionClearButton { "
            f"background: transparent; color: {colors['accent']}; "
            "border: 0; padding: 6px 4px; font-weight: 600; }"
            "QLabel#settingsSectionHeading { "
            f"color: {colors['text']}; font-size: 15px; font-weight: 700; }}"
            "QLabel#settingsRowTitle { "
            f"color: {colors['text']}; font-size: 14px; font-weight: 600; }}"
            "QLabel#settingsRowDescription { "
            f"color: {colors['muted']}; font-size: 11px; }}"
            "QToolButton#settingsExpandButton { "
            f"background: transparent; color: {colors['text']}; border: 0; "
            "padding: 6px; }"
            "QToolButton#settingsExpandButton:hover { "
            f"background: {colors['hover']}; border-radius: 6px; }}"
            "QLabel#settingsStatus { "
            f"background: transparent; color: {colors['error']}; "
            "border: 0; padding: 0; }"
            "QFrame#offlineState { "
            f"background: transparent; border: 1px solid {colors['border']}; "
            "border-radius: 18px; }"
            "QFrame#playerSurface { "
            f"background: {colors['player_surface']}; border-radius: 12px; }}"
            "QFrame#immersiveAudioArtwork { "
            f"background: {colors['player_surface']}; "
            f"border: 1px solid {colors['border']}; border-radius: 10px; }}"
            "QFrame#immersiveAudioArtwork QLabel { "
            "background: transparent; border: 0; }"
            "QWidget#playerOverlayHost { background: transparent; }"
            "QLabel#playerCover { "
            f"background: {colors['accent']}; color: {colors['accent_text']}; "
            "font-size: 25px; font-weight: 700; border-radius: 3px; }"
            "QLineEdit, QComboBox, QListWidget { "
            f"background: {colors['input']}; border: 1px solid {colors['border']}; "
            f"color: {colors['text']}; border-radius: 8px; padding: 8px; }}"
            "QListWidget#downloadQueueList { "
            f"background: {colors['input']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; }}"
            "QListWidget#downloadQueueList::item { "
            f"color: {colors['text']}; padding: 9px 10px; }}"
            "QLineEdit { border-radius: 10px; padding: 11px 14px; }"
            "QLineEdit:focus, QComboBox:focus { "
            f"border-color: {colors['accent']}; }}"
            "QComboBox QAbstractItemView { "
            f"background: {colors['input']}; color: {colors['text']}; "
            f"selection-background-color: {colors['accent']}; "
            f"selection-color: {colors['accent_text']}; }}"
            "QPushButton { "
            f"background: {colors['surface']}; color: {colors['secondary_text']}; "
            "border: 0; border-radius: 9px; padding: 9px 14px; }"
            "QPushButton:hover { "
            f"background: {colors['hover']}; }}"
            "QPushButton:checked, QPushButton#primaryButton { "
            f"background: {colors['accent']}; color: {colors['accent_text']}; }}"
            "QPushButton#primaryButton { font-weight: 700; }"
            "QPushButton#primaryButton:hover { "
            f"background: {colors['accent_hover']}; }}"
            "QPushButton#playlistHeaderAction { "
            f"background: {colors['hover']}; "
            f"color: {colors['secondary_text']}; "
            f"border: 1px solid {colors['border']}; }}"
            "QPushButton#playlistHeaderAction:hover { "
            f"background: {colors['surface']}; "
            f"border-color: {colors['accent']}; }}"
            "QPushButton#libraryTab { "
            f"background: transparent; color: {colors['secondary_text']}; "
            "border-radius: 0; border-bottom: 2px solid transparent; "
            "padding: 10px 12px; }"
            "QPushButton#libraryTab:checked { "
            f"background: transparent; color: {colors['accent']}; "
            f"border-bottom: 2px solid {colors['accent']}; }}"
            "QPushButton#libraryPrimaryButton { "
            f"background: {colors['accent']}; "
            f"color: {colors['accent_text']}; font-weight: 700; }}"
            "QPushButton#libraryPrimaryButton:hover { "
            f"background: {colors['accent_hover']}; }}"
            "QComboBox#libraryFilter { "
            f"background: transparent; color: {colors['accent']}; border: 0; "
            "padding: 6px 4px; }"
            "QComboBox#libraryFilter::drop-down { "
            "width: 18px; border: 0; }"
            "QPushButton#musicArtistCard { "
            f"background: transparent; color: {colors['text']}; "
            "border: 1px solid transparent; border-radius: 9px; "
            "padding: 0; }"
            "QPushButton#musicArtistCard:hover { "
            f"background: {colors['surface']}; "
            f"border-color: {colors['border']}; }}"
            "QLabel#musicArtistSectionLabel { "
            f"background: transparent; color: {colors['accent']}; "
            "font-size: 19px; font-weight: 600; }"
            "QLabel#musicArtistName { "
            f"background: transparent; color: {colors['text']}; "
            "font-size: 13px; font-weight: 600; }"
            "QPushButton#musicArtistPlayButton, "
            "QPushButton#musicArtistMoreButton { "
            "background: rgba(15, 16, 19, 210); color: #f4f5f7; "
            "border: 1px solid rgba(255, 255, 255, 90); "
            "border-radius: 18px; padding: 0; font-size: 15px; "
            "font-weight: 700; }"
            "QPushButton#musicArtistPlayButton:hover, "
            "QPushButton#musicArtistMoreButton:hover { "
            f"background: {colors['accent']}; "
            f"color: {colors['accent_text']}; }}"
            "QWidget#musicTrackRow, QWidget#musicColumnHeader { "
            "background: transparent; }"
            "QWidget#musicTrackRow[playing=\"true\"] { "
            f"background: {music_playing_background}; "
            f"border: 1px solid {music_playing_border}; "
            "border-radius: 8px; }"
            "QWidget#musicTrackRow[playing=\"true\"] "
            "QLabel#musicTrackTitle { "
            f"color: {colors['text']}; font-weight: 700; "
            "background: transparent; }"
            "QWidget#musicTrackRow[playing=\"true\"] "
            "QLabel#musicTrackCell { "
            f"color: {colors['muted']}; background: transparent; }}"
            "QWidget#musicTrackRow[playing=\"true\"] "
            "QPushButton#musicTrackPlayButton { "
            "background: transparent; padding: 0; border-radius: 20px; }"
            "QWidget#musicTrackRow[playing=\"true\"] "
            "QPushButton#musicTrackPlayButton:hover { "
            f"background: {colors['hover']}; }}"
            "QWidget#musicTrackPlayingIndicator { "
            "background: transparent; }"
            "QWidget#settingsFolderRow { "
            f"background: {colors['input']}; "
            f"border: 1px solid {colors['border']}; border-radius: 8px; }}"
            "QWidget#settingsFolderRow QLabel { background: transparent; }"
            "QPushButton#settingsRemoveFolderButton { "
            f"background: transparent; color: {colors['muted']}; "
            f"border: 1px solid {colors['border']}; "
            "padding: 6px 10px; }"
            "QPushButton#settingsRemoveFolderButton:hover { "
            f"background: {colors['hover']}; color: {colors['text']}; }}"
            "QListWidget#playlistGrid { "
            "background: transparent; border: 0; outline: 0; }"
            "QListWidget#playlistGrid::item { "
            "background: transparent; border: 0; }"
            "QListWidget#playlistGrid::item:selected { "
            f"background: {colors['hover']}; border-radius: 12px; }}"
            "QListWidget#playlistCompactList { "
            "background: transparent; border: 0; outline: 0; "
            "padding: 4px 0; }"
            "QListWidget#playlistCompactList::item { "
            "background: transparent; border: 0; border-radius: 8px; "
            "padding: 5px 8px; }"
            "QListWidget#playlistCompactList::item:hover { "
            f"background: {colors['hover']}; }}"
            "QListWidget#playlistCompactList::item:selected { "
            f"background: {colors['hover']}; color: {colors['text']}; }}"
            "QListWidget#playlistSidebarList { "
            "background: transparent; border: 0; outline: 0; padding: 0; "
            "font-size: 14px; font-weight: 600; }"
            "QListWidget#playlistSidebarList::item { "
            "background: transparent; border: 0; border-radius: 6px; "
            "padding: 8px 10px 8px 34px; margin: 1px 0; }"
            "QListWidget#playlistSidebarList::item:hover { "
            f"background: {colors['hover']}; }}"
            "QListWidget#playlistSidebarList::item:selected { "
            f"background: {colors['hover']}; color: {colors['accent']}; }}"
            "QWidget#playlistCard { "
            f"background: {colors['surface']}; "
            f"border: 1px solid {colors['border']}; border-radius: 10px; }}"
            "QWidget#playlistCard:hover { "
            f"border-color: {colors['accent']}; }}"
            "QLabel#playlistCardCover { "
            f"background: {colors['input']}; border-radius: 6px; }}"
            "QLabel#playlistCardTitle { "
            f"background: transparent; color: {colors['text']}; "
            "font-size: 16px; font-weight: 700; }"
            "QLabel#playlistCardCount { "
            f"background: transparent; color: {colors['secondary_text']}; "
            "font-size: 13px; font-weight: 500; }"
            "QWidget#playlistTrackRow { background: transparent; "
            f"border-bottom: 1px solid {colors['border']}; }}"
            "QLabel#musicTrackTitle, QLabel#musicTrackCell { "
            "background: transparent; }"
            "QLabel#musicTrackTitle { font-weight: 600; }"
            "QLabel#musicLibraryLoadingLabel { "
            f"color: {colors['accent']}; font-weight: 600; }}"
            "QPushButton#musicTrackPlayButton { "
            f"background: transparent; color: {colors['accent']}; border: 0; "
            "border-radius: 18px; padding: 0; "
            "font-size: 18px; font-weight: 800; }"
            "QPushButton#musicTrackPlayButton:hover { "
            f"background: {colors['hover']}; "
            f"color: {colors['accent_highlight']}; }}"
            "QCheckBox#musicTrackSelectionCheckbox, "
            "QCheckBox#videoSelectAllCheckbox, "
            "QCheckBox#musicSelectAllCheckbox, "
            "QCheckBox#playlistSelectAllCheckbox, "
            "QCheckBox#playQueueSelectAllCheckbox, "
            "QCheckBox#playQueueSelectionCheckbox { "
            "background: transparent; }"
            "QPushButton:disabled { "
            f"color: {colors['disabled']}; }}"
            "QListWidget::item:selected { "
            f"background: {colors['accent']}; color: {colors['accent_text']}; }}"
            "QListWidget::item { padding: 7px 9px; margin: 2px 3px; "
            "border-radius: 6px; }"
            "QListWidget::item:hover { "
            f"background: {colors['hover']}; }}"
            "QListWidget#musicAlbumGrid { "
            "background: transparent; border: 0; padding: 0; }"
            "QListWidget#musicAlbumGrid::item, "
            "QListWidget#musicAlbumGrid::item:selected, "
            "QListWidget#musicAlbumGrid::item:hover { "
            "border: 0; padding: 0; margin: 0; }"
            "QListWidget#videoLibraryFoldersGrid { "
            "background: transparent; border: 0; padding: 0; outline: 0; }"
            "QListWidget#videoLibraryFoldersGrid::item, "
            "QListWidget#videoLibraryFoldersGrid::item:selected, "
            "QListWidget#videoLibraryFoldersGrid::item:hover { "
            "background: transparent; border: 0; padding: 0; margin: 0; }"
            "QPushButton#videoFolderCard { "
            f"background: {colors['surface']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; "
            "border-radius: 9px; padding: 0; text-align: left; }"
            "QPushButton#videoFolderCard:hover { "
            f"border-color: {colors['accent']}; }}"
            "QLabel#videoFolderCardCover { "
            f"background: {colors['input']}; border-radius: 6px; }}"
            "QLabel#videoFolderCardTitle { "
            f"background: transparent; color: {colors['text']}; "
            "font-size: 13px; font-weight: 700; }"
            "QLabel#videoFolderCardCount { "
            f"background: transparent; color: {colors['muted']}; "
            "font-size: 11px; }"
            "QPushButton#videoFolderOverlayButton { "
            "background: rgba(15, 16, 19, 210); color: #f4f5f7; "
            "border: 1px solid rgba(255, 255, 255, 90); "
            "border-radius: 14px; padding: 0; font-size: 14px; "
            "font-weight: 700; }"
            "QPushButton#videoFolderOverlayButton:hover { "
            f"background: {colors['accent']}; "
            f"color: {colors['accent_text']}; }}"
            "QLabel#videoLibraryFolderRoot { "
            f"background: transparent; color: {colors['text']}; "
            "font-size: 15px; font-weight: 600; }"
            "QPushButton#videoFolderBreadcrumb { "
            f"background: transparent; color: {colors['muted']}; "
            "border: 0; padding: 2px 0; }"
            "QPushButton#videoFolderBreadcrumb:hover { "
            f"color: {colors['accent']}; }}"
            "QListWidget#musicLibraryList, QListWidget#playlistTrackList { "
            "background: transparent; "
            f"alternate-background-color: {colors['surface']}; "
            "border: 0; padding: 0; }"
            "QListWidget#musicLibraryList::item, "
            "QListWidget#playlistTrackList::item { "
            "padding: 0; margin: 0; border: 0; }"
            "QListWidget#musicLibraryList::item:selected, "
            "QListWidget#playlistTrackList::item:selected { "
            f"background: {colors['hover']}; color: {colors['text']}; }}"
            "QProgressBar { "
            f"background: {colors['input']}; border: 0; border-radius: 5px; "
            "height: 10px; text-align: center; }"
            "QProgressBar::chunk { "
            f"background: {colors['accent']}; border-radius: 5px; }}"
            "QSlider::groove:horizontal { "
            f"height: 4px; background: {colors['border']}; border-radius: 2px; }}"
            "QSlider::sub-page:horizontal { "
            f"background: {colors['accent']}; border-radius: 2px; }}"
            "QSlider::handle:horizontal { "
            f"width: 12px; margin: -5px 0; background: {colors['accent']}; "
            "border-radius: 6px; }"
            "QSlider::handle:horizontal:hover { "
            f"background: {colors['accent_highlight']}; }}"
            "QSlider#playerSeekSlider::groove:horizontal { "
            "height: 2px; background: #a7a7a7; border-radius: 1px; }"
            "QSlider#playerSeekSlider::sub-page:horizontal { "
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            f"stop:0 {colors['accent']}, "
            f"stop:1 {colors['accent_highlight']}); border-radius: 1px; }}"
            "QSlider#playerSeekSlider::handle:horizontal { "
            f"width: 10px; margin: -4px 0; background: {colors['accent']}; "
            f"border: 2px solid {colors['surface']}; border-radius: 6px; }}"
            "QSlider#playerSeekSlider[immersive=\"true\"]::groove:horizontal { "
            "height: 5px; background: #858b96; border-radius: 3px; }"
            "QSlider#playerSeekSlider[immersive=\"true\"]::sub-page:horizontal { "
            f"background: {colors['accent']}; border-radius: 3px; }}"
            "QSlider#playerSeekSlider[immersive=\"true\"]::handle:horizontal { "
            f"width: 16px; margin: -6px 0; background: {colors['accent']}; "
            f"border: 2px solid {colors['surface']}; border-radius: 9px; }}"
            "QPushButton#playerControlButton { "
            f"background: transparent; color: {colors['text']}; border: 0; "
            "border-radius: 18px; padding: 0; font-size: 16px; }"
            "QPushButton#playerControlButton:hover, "
            "QPushButton#playerControlButton:checked { "
            f"background: {colors['hover']}; color: {colors['accent']}; }}"
            "QPushButton#playerMainButton { "
            f"background: transparent; color: {colors['text']}; "
            "border: 0; border-radius: 26px; padding: 0; }"
            "QScrollBar:vertical { "
            f"width: 9px; background: {colors['window']}; }}"
            "QScrollBar::handle:vertical { "
            f"background: {colors['scrollbar']}; border-radius: 4px; "
            "min-height: 28px; }"
            "QMenu { "
            f"background: {colors['surface']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; }}"
            "QMenu::item:selected { "
            f"background: {colors['accent']}; color: {colors['accent_text']}; }}"
            "QMenu#playerOptionsMenu, QMenu#playerSpeedMenu { "
            f"background: {colors['surface']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; "
            "border-radius: 10px; padding: 6px; }"
            "QMenu#playerOptionsMenu::item, "
            "QMenu#playerSpeedMenu::item { "
            "min-height: 22px; padding: 8px 34px 8px 34px; "
            "margin: 1px 2px; border-radius: 6px; }"
            "QMenu#playerOptionsMenu::item:selected, "
            "QMenu#playerSpeedMenu::item:selected { "
            f"background: {colors['hover']}; color: {colors['text']}; }}"
            "QMenu#playerOptionsMenu::item:disabled, "
            "QMenu#playerSpeedMenu::item:disabled { "
            f"color: {colors['disabled']}; }}"
            "QMenu#playerOptionsMenu::separator, "
            "QMenu#playerSpeedMenu::separator { "
            f"height: 1px; background: {colors['border']}; "
            "margin: 5px 8px; }"
        )
        self.view.set_theme(colors)
        self.home_feed_skeleton.set_theme(colors)
        self.video_delegate.set_theme({
            "surface": colors["surface"],
            "window": colors["window"],
            "muted": colors["muted"],
            "text": colors["card_text"],
            "secondary_text": colors["card_secondary"],
            "duration_text": colors["card_duration"],
            "accent": colors["accent"],
            "hover": colors["hover"],
            "border": colors["border"],
        })
        if hasattr(self, "video_library_card_delegate"):
            self.video_library_card_delegate.set_theme(colors)
            self.video_library_list.viewport().update()
        if hasattr(self, "player_spinner"):
            self.player_spinner.set_accent_color(colors["accent"])
        if hasattr(self, "music_library_spinner"):
            self.music_library_spinner.set_accent_color(colors["accent"])
        for icon_label in self.findChildren(QLabel, "settingsIcon"):
            icon_kind = icon_label.property("settingsIconKind")
            icon_label.setPixmap(
                create_settings_icon(
                    icon_kind,
                    24,
                    colors["secondary_text"],
                )
            )
        for add_folder_button in self.findChildren(
            QPushButton,
            "settingsAddFolderButton",
        ):
            add_folder_button.setIcon(
                QIcon(
                    create_settings_icon(
                        "folder",
                        18,
                        colors["secondary_text"],
                    )
                )
            )
        if hasattr(self, "music_library_list"):
            for index in range(self.music_library_list.count()):
                item = self.music_library_list.item(index)
                if item.data(Qt.ItemDataRole.UserRole + 1) == "group_heading":
                    item.setForeground(QColor(colors["accent"]))
        confirmation_toast = getattr(self, "confirmation_toast", None)
        if confirmation_toast is not None:
            confirmation_toast.set_theme_colors(colors)
        if hasattr(self, "shuffle_button"):
            self.update_player_transport_icons()
        if hasattr(self, "sidebar_buttons"):
            for name in (
                "Home",
                "Video Library",
                "Play Queue",
                "Downloader",
                "Downloaded",
                "Playlists",
                "Settings",
            ):
                self.sidebar_buttons[name].setIcon(
                    self.create_sidebar_navigation_icon(name)
                )
        self.update_music_track_playing_state()
        self.view.viewport().update()

    def show_confirmation_toast(self, message):
        if not hasattr(self, "confirmation_toast"):
            self.confirmation_toast = ConfirmationToast(self.centralWidget())
        self.confirmation_toast.set_theme_colors(self.theme_colors())
        self.confirmation_toast.show_message(message)

    def show_playlist_detail_message(self, message):
        if (
            self.current_playlist_name is not None
            and hasattr(self, "playlist_detail_status")
        ):
            self.playlist_detail_status.setText(message)
            return
        self.show_confirmation_toast(message)

    def persist_settings(self):
        try:
            services.save_json(services.SETTINGS_FILE, self.settings)
        except (OSError, TypeError, ValueError) as error:
            message = f"Couldn't save settings: {error}"
            if hasattr(self, "settings_status_label"):
                self.settings_status_label.setText(message)
                self.settings_status_label.show()
            QMessageBox.warning(self, "Settings save failed", message)
            return False
        if hasattr(self, "settings_status_label"):
            self.settings_status_label.clear()
            self.settings_status_label.hide()
        return True

    def change_appearance_mode(self, selection):
        mode = "System" if selection == "Use system setting" else selection
        if mode not in ("System", "Light", "Dark"):
            return False
        previous_mode = self.appearance_mode_preference
        previous_setting = self.settings.get("appearance_mode")
        self.appearance_mode_preference = mode
        self.settings["appearance_mode"] = mode
        if not self.persist_settings():
            self.appearance_mode_preference = previous_mode
            if previous_setting is None:
                self.settings.pop("appearance_mode", None)
            else:
                self.settings["appearance_mode"] = previous_setting
            self.apply_theme()
            if hasattr(self, "settings_theme_combo"):
                text = (
                    "Use system setting"
                    if previous_mode == "System"
                    else previous_mode
                )
                blocked = self.settings_theme_combo.blockSignals(True)
                self.settings_theme_combo.setCurrentText(text)
                self.settings_theme_combo.blockSignals(blocked)
            return False
        self.apply_theme()
        return True

    def change_accent_color(self, name):
        if name not in services.ACCENT_PALETTES:
            return False
        previous_accent = self.accent_color_preference
        previous_setting = self.settings.get("accent_color")
        self.accent_color_preference = name
        self.settings["accent_color"] = name
        if not self.persist_settings():
            self.accent_color_preference = previous_accent
            if previous_setting is None:
                self.settings.pop("accent_color", None)
            else:
                self.settings["accent_color"] = previous_setting
            self.apply_theme()
            if hasattr(self, "settings_accent_combo"):
                blocked = self.settings_accent_combo.blockSignals(True)
                self.settings_accent_combo.setCurrentText(previous_accent)
                self.settings_accent_combo.blockSignals(blocked)
            return False
        self.apply_theme()
        return True

    def save_download_folder_preference(self, folder):
        folder = Path(folder).expanduser()
        previous_folder = self.download_folder
        previous_setting = self.settings.get("download_folder")
        self.download_folder = folder
        self.settings["download_folder"] = str(folder)
        if not self.persist_settings():
            self.download_folder = previous_folder
            if previous_setting is None:
                self.settings.pop("download_folder", None)
            else:
                self.settings["download_folder"] = previous_setting
            self.update_download_folder_labels()
            return False
        self.update_download_folder_labels()
        return True

    def change_remember_recent_media(self, enabled):
        previous_value = self.remember_recent_media
        previous_setting = self.settings.get("remember_recent_media")
        had_previous_setting = "remember_recent_media" in self.settings
        self.remember_recent_media = bool(enabled)
        self.settings["remember_recent_media"] = self.remember_recent_media
        if not self.persist_settings():
            self.remember_recent_media = previous_value
            if had_previous_setting:
                self.settings["remember_recent_media"] = previous_setting
            else:
                self.settings.pop("remember_recent_media", None)
            if hasattr(self, "remember_recent_media_checkbox"):
                blocked = self.remember_recent_media_checkbox.blockSignals(True)
                self.remember_recent_media_checkbox.setChecked(previous_value)
                self.remember_recent_media_checkbox.blockSignals(blocked)
            return False
        if self.remember_recent_media:
            self.save_last_music_playback()
        return True

    def change_online_art_lookup(self, enabled):
        previous_value = self.lookup_missing_music_art_online
        previous_setting = self.settings.get("lookup_missing_music_art_online")
        had_previous_setting = "lookup_missing_music_art_online" in self.settings
        self.lookup_missing_music_art_online = bool(enabled)
        self.settings["lookup_missing_music_art_online"] = (
            self.lookup_missing_music_art_online
        )
        if not self.persist_settings():
            self.lookup_missing_music_art_online = previous_value
            if had_previous_setting:
                self.settings["lookup_missing_music_art_online"] = previous_setting
            else:
                self.settings.pop("lookup_missing_music_art_online", None)
            if hasattr(self, "online_art_lookup_checkbox"):
                blocked = self.online_art_lookup_checkbox.blockSignals(True)
                self.online_art_lookup_checkbox.setChecked(previous_value)
                self.online_art_lookup_checkbox.blockSignals(blocked)
            return False
        if self.lookup_missing_music_art_online:
            paths = {
                Path(entry["path"])
                for entry in getattr(self, "music_library_entries", [])
                if entry.get("path")
            }
            if self.current_video_item is not None:
                current_path = self.local_audio_path(self.current_video_item)
                if current_path is not None:
                    paths.add(current_path)
            for playlist_items in self.playlists.values():
                if not isinstance(playlist_items, list):
                    continue
                for item in playlist_items:
                    path = self.local_audio_path(item)
                    if path is not None:
                        paths.add(path)
            for path in paths:
                try:
                    MusicArtworkWorker.cache_path_for(path).with_suffix(
                        ".none"
                    ).unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    logging.warning(
                        "Couldn't clear the missing-art marker for %s",
                        path,
                        exc_info=True,
                    )
            if (
                self.current_video_item is not None
                and self.local_audio_path(self.current_video_item) is not None
            ):
                self.update_player_cover(self.current_video_item)
        return True

    @staticmethod
    def local_audio_path(item):
        if isinstance(item, dict):
            value = item.get("local_path") or item.get("path")
        elif isinstance(item, (str, os.PathLike)):
            value = item
        else:
            return None
        if not isinstance(value, (str, os.PathLike)):
            return None
        path = Path(value)
        if path.suffix.lower() not in services.AUDIO_FILE_EXTENSIONS:
            return None
        return path

    @staticmethod
    def local_video_path(item):
        if not isinstance(item, dict):
            return None
        value = item.get("local_path") or item.get("path")
        if not isinstance(value, (str, os.PathLike)):
            return None
        path = Path(value)
        if (
            path.suffix.lower() not in services.VIDEO_FILE_EXTENSIONS
            or not path.is_file()
        ):
            return None
        return path

    def save_last_music_playback(self):
        current_item = self.current_video_item
        if not self.remember_recent_media or current_item is None:
            return False
        current_path = self.local_audio_path(current_item)
        if current_path is None or not current_path.is_file():
            return False

        current_key = self.queue_item_key({"local_path": current_path})
        queue_paths = []
        current_index = None
        for index, item in enumerate(self.playback_items):
            path = self.local_audio_path(item)
            if path is None or not path.is_file():
                continue
            if (
                index == self.playback_index
                and self.queue_item_key({"local_path": path}) == current_key
            ):
                current_index = len(queue_paths)
            queue_paths.append(str(path))

        matching_indices = [
            index
            for index, path in enumerate(queue_paths)
            if self.queue_item_key({"local_path": path}) == current_key
        ]
        if current_index not in matching_indices:
            current_index = matching_indices[0] if matching_indices else None
        if current_index is None:
            queue_paths = [str(current_path)]
            current_index = 0

        playlist_matches = []
        for name, items in self.playlists.items():
            if not isinstance(items, list):
                continue
            if any(
                (path := self.local_audio_path(item)) is not None
                and self.queue_item_key({"local_path": path}) == current_key
                for item in items
            ):
                playlist_matches.append(name)
        playlist_name = (
            self.current_playlist_name
            if self.current_playlist_name in playlist_matches
            else playlist_matches[0] if playlist_matches else None
        )

        previous_value = self.settings.get("last_music_playback")
        had_previous_value = "last_music_playback" in self.settings
        self.settings["last_music_playback"] = {
            "path": str(current_path),
            "queue": queue_paths,
            "index": current_index,
            "playlist_name": playlist_name,
        }
        if not self.persist_settings():
            if had_previous_value:
                self.settings["last_music_playback"] = previous_value
            else:
                self.settings.pop("last_music_playback", None)
            return False
        return True

    def restore_last_music_playback(self):
        if not self.remember_recent_media:
            return False
        saved = self.settings.get("last_music_playback")
        if not isinstance(saved, dict):
            return False
        path_value = saved.get("path")
        if not isinstance(path_value, str):
            return False
        current_path = self.local_audio_path(path_value)
        if current_path is None or not current_path.is_file():
            self.play_queue_status_label.setText(
                "The remembered music file isn't available."
            )
            return False

        current_key = self.queue_item_key({"local_path": current_path})
        queue_paths = []
        saved_queue = saved.get("queue")
        if isinstance(saved_queue, list):
            for value in saved_queue:
                if not isinstance(value, str):
                    continue
                path = self.local_audio_path(value)
                if path is not None and path.is_file():
                    queue_paths.append(path)
        matching_indices = [
            index
            for index, path in enumerate(queue_paths)
            if self.queue_item_key({"local_path": path}) == current_key
        ]
        try:
            saved_index = int(saved.get("index", -1))
        except (TypeError, ValueError):
            saved_index = -1
        if (
            0 <= saved_index < len(queue_paths)
            and self.queue_item_key(
                {"local_path": queue_paths[saved_index]}
            ) == current_key
        ):
            current_index = saved_index
        elif matching_indices:
            current_index = matching_indices[0]
        else:
            queue_paths = [current_path]
            current_index = 0

        playlist_name = saved.get("playlist_name")
        playlist_items = (
            self.playlists.get(playlist_name)
            if isinstance(playlist_name, str)
            else None
        )
        if (
            not isinstance(playlist_name, str)
            or not isinstance(playlist_items, list)
            or not any(
                (path := self.local_audio_path(item)) is not None
                and self.queue_item_key({"local_path": path}) == current_key
                for item in playlist_items
            )
        ):
            playlist_name = None

        self.playback_items = [
            {
                "local_path": str(path),
                "source": "Music Library",
                "title": path.stem,
            }
            for path in queue_paths
        ]
        self.playback_index = current_index
        self.current_playlist_name = playlist_name
        self.restored_music_pending = True
        title = current_path.stem
        self.player_title.setText(title)
        self.player_page_title.setText("")
        self.player_subtitle.setText("Ready to resume")
        self.player_status.setText("")
        self.update_player_cover({})
        self.set_player_play_state("Resume")
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.source_button.setEnabled(False)
        self.expand_button.setEnabled(False)
        self.play_queue_status_label.setText(
            f"Ready to resume: {title}."
        )
        self.refresh_play_queue()
        return True

    @staticmethod
    def normalize_library_locations(paths):
        locations = []
        seen = set()
        for value in paths:
            path = Path(value).expanduser()
            normalized = os.path.normcase(
                os.path.abspath(os.path.normpath(str(path)))
            )
            if normalized not in seen:
                locations.append(str(path))
                seen.add(normalized)
        return locations

    @staticmethod
    def default_library_locations(media_type):
        folder_name = "Videos" if media_type == "video" else "Music"
        roots = [Path.home() / folder_name]
        if media_type == "music":
            roots.extend((services.DOWNLOAD_DIR, services.LEGACY_DOWNLOAD_DIR))
        for variable in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            one_drive = os.environ.get(variable)
            if one_drive:
                roots.append(Path(one_drive) / folder_name)
        return HomeWindow.normalize_library_locations(roots)

    def load_library_locations(self, media_type):
        configured = self.settings.get(f"{media_type}_library_locations")
        if not isinstance(configured, list):
            return self.default_library_locations(media_type)
        valid = [
            path for path in configured
            if isinstance(path, str) and path.strip()
        ]
        return self.normalize_library_locations(valid)

    def set_library_locations(self, media_type, locations):
        attribute = f"{media_type}_library_locations"
        setting_key = f"{media_type}_library_locations"
        previous_locations = getattr(self, attribute)
        previous_setting = self.settings.get(setting_key)
        normalized = self.normalize_library_locations(locations)
        setattr(self, attribute, normalized)
        self.settings[setting_key] = list(normalized)
        if not self.persist_settings():
            setattr(self, attribute, previous_locations)
            if previous_setting is None:
                self.settings.pop(setting_key, None)
            else:
                self.settings[setting_key] = previous_setting
            self.refresh_library_folder_list(media_type)
            if media_type == "video" and hasattr(
                self, "video_library_folders_list"
            ):
                self.refresh_video_library_folder_view()
            return False
        self.refresh_library_folder_list(media_type)
        if media_type == "video" and hasattr(
            self, "video_library_folders_list"
        ):
            self.refresh_video_library_folder_view()
        if self.content_stack.currentWidget() is self.video_library_page:
            if media_type == "video":
                self.refresh_video_library()
        if (
            media_type == "music"
            and self.content_stack.currentWidget() is self.music_library_page
        ):
            self.refresh_music_library()
        return True

    def set_video_library_locations(self, locations):
        return self.set_library_locations("video", locations)

    def set_music_library_locations(self, locations):
        return self.set_library_locations("music", locations)

    def add_library_folder(self, media_type, folder=None):
        folder_name = "video" if media_type == "video" else "music"
        if folder is None:
            folder = QFileDialog.getExistingDirectory(
                self,
                f"Add {folder_name} library folder",
                str(Path.home()),
            )
        if not folder:
            return False
        normalized = os.path.normcase(
            os.path.abspath(os.path.normpath(str(Path(folder).expanduser())))
        )
        if any(
            os.path.normcase(
                os.path.abspath(os.path.normpath(existing))
            ) == normalized
            for existing in getattr(self, f"{media_type}_library_locations")
        ):
            self.settings_status_label.setText(
                f"That folder is already in the {folder_name} library."
            )
            self.settings_status_label.show()
            return False
        locations = getattr(self, f"{media_type}_library_locations")
        return self.set_library_locations(
            media_type,
            [*locations, str(Path(folder).expanduser())],
        )

    def add_video_library_folder(self, folder=None):
        return self.add_library_folder("video", folder)

    def add_music_library_folder(self, folder=None):
        return self.add_library_folder("music", folder)

    def remove_library_folder(self, media_type, folder):
        normalized = os.path.normcase(
            os.path.abspath(os.path.normpath(folder))
        )
        remaining = [
            location
            for location in getattr(self, f"{media_type}_library_locations")
            if os.path.normcase(
                os.path.abspath(os.path.normpath(location))
            ) != normalized
        ]
        return self.set_library_locations(media_type, remaining)

    def remove_video_library_folder(self, folder):
        return self.remove_library_folder("video", folder)

    def remove_music_library_folder(self, folder):
        return self.remove_library_folder("music", folder)

    def refresh_library_folder_list(self, media_type):
        layout = getattr(
            self,
            f"{media_type}_library_folder_list_layout",
            None,
        )
        if layout is None:
            return
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        locations = getattr(self, f"{media_type}_library_locations")
        if not locations:
            empty = QLabel("No folders configured.")
            empty.setObjectName("muted")
            layout.addWidget(empty)
            return
        for folder in locations:
            row = QWidget()
            row.setObjectName("settingsFolderRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 7, 10, 7)
            folder_label = QLabel(folder)
            folder_label.setWordWrap(True)
            folder_label.setObjectName("muted")
            folder_label.setToolTip(folder)
            row_layout.addWidget(folder_label, 1)
            remove_button = QPushButton("Remove")
            remove_button.setObjectName("settingsRemoveFolderButton")
            remove_button.setAccessibleName(f"Remove folder {folder}")
            remove_button.clicked.connect(
                lambda _checked=False, path=folder:
                self.remove_library_folder(media_type, path)
            )
            row_layout.addWidget(remove_button)
            layout.addWidget(row)

    def refresh_video_library_folder_list(self):
        self.refresh_library_folder_list("video")

    def refresh_music_library_folder_list(self):
        self.refresh_library_folder_list("music")

    def update_download_folder_labels(self):
        path_text = str(self.download_folder)
        for label_name in (
            "settings_download_folder_label",
            "download_folder_label",
        ):
            label = getattr(self, label_name, None)
            if label is not None:
                label.setText(path_text)
                label.setToolTip(path_text)

    def reset_download_folder(self):
        self.save_download_folder_preference(services.DOWNLOAD_DIR)

    def build_player_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.player_page_layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.player_page_header = QWidget()
        header = QHBoxLayout(self.player_page_header)
        header.setContentsMargins(0, 0, 0, 0)
        self.player_page_title = QLabel("")
        self.player_page_title.hide()
        self.player_page_header.hide()

        self.player_status = QLabel("")
        self.player_status.setObjectName("muted")
        layout.addWidget(self.player_status)

        self.player_container = QWidget()
        self.player_container.setMouseTracking(True)
        self.player_container.setAttribute(
            Qt.WidgetAttribute.WA_AcceptTouchEvents,
            True,
        )
        player_layers = QStackedLayout(self.player_container)
        self.player_layers = player_layers
        player_layers.setContentsMargins(0, 0, 0, 0)
        player_layers.setStackingMode(
            QStackedLayout.StackingMode.StackAll
        )

        self.player_surface = VlcVideoSurface()
        self.player_surface.setObjectName("playerSurface")
        self.player_surface.setMouseTracking(True)
        self.player_surface.setAttribute(
            Qt.WidgetAttribute.WA_AcceptTouchEvents,
            True,
        )
        self.player_surface.setMinimumSize(320, 220)
        player_layers.addWidget(self.player_surface)
        self.player_gesture_overlay = QLabel(self.player_surface)
        self.player_gesture_overlay.setObjectName("playerGestureOverlay")
        self.player_gesture_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.player_gesture_overlay.setFixedSize(88, 88)
        self.player_gesture_overlay.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True,
        )
        self.player_gesture_overlay.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        self.player_gesture_overlay.setStyleSheet(
            "background: rgba(12, 14, 18, 185); "
            "border-radius: 44px; color: #ffffff; "
            "font-size: 44px; font-weight: 700;"
        )
        self.player_gesture_overlay.hide()

        self.player_overlay_host = QWidget()
        self.player_overlay_host.setObjectName("playerOverlayHost")
        self.player_overlay_host.setAttribute(
            Qt.WidgetAttribute.WA_NativeWindow,
            True,
        )
        self.player_overlay_host.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True,
        )
        self.player_overlay_host.setAttribute(
            Qt.WidgetAttribute.WA_NoSystemBackground,
            True,
        )
        self.player_overlay_host.setMouseTracking(True)
        self.player_overlay_host.setAttribute(
            Qt.WidgetAttribute.WA_AcceptTouchEvents,
            True,
        )
        player_layers.addWidget(self.player_overlay_host)
        self.player_overlay_host.hide()

        self.player_loading_overlay = QWidget(self.player_surface)
        self.player_loading_overlay.setObjectName("playerLoadingOverlay")
        self.player_loading_overlay.setAttribute(
            Qt.WidgetAttribute.WA_NoSystemBackground,
            True,
        )
        self.player_loading_overlay.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground,
            True,
        )
        self.player_loading_overlay.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        self.player_loading_overlay.setStyleSheet(
            "background: transparent;"
        )
        self.player_surface_spinner = LoadingSpinner()
        self.player_surface_spinner.setFixedSize(44, 44)
        self.player_surface_spinner.set_accent_color(
            self.theme_colors()["accent"]
        )
        self.player_surface_spinner.setParent(self.player_loading_overlay)
        self.player_loading_label = QLabel("Loading video…")
        self.player_loading_label.setStyleSheet(
            "color: #e8e8e8; font-size: 13px; font-weight: 700;"
        )
        self.player_loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.player_loading_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        self.player_loading_label.setParent(self.player_loading_overlay)
        self.player_loading_label.adjustSize()
        self.player_surface_spinner.raise_()
        self.player_loading_label.raise_()
        self.player_loading_overlay.hide()
        self.player_spinner = self.player_surface_spinner

        self.immersive_audio_artwork = QFrame(self.player_overlay_host)
        self.immersive_audio_artwork.setObjectName(
            "immersiveAudioArtwork"
        )
        self.immersive_audio_artwork.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        artwork_layout = QVBoxLayout(self.immersive_audio_artwork)
        artwork_layout.setContentsMargins(1, 1, 1, 1)
        self.immersive_audio_artwork_image = QLabel()
        self.immersive_audio_artwork_image.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        artwork_layout.addWidget(self.immersive_audio_artwork_image)
        self.immersive_audio_artwork.hide()
        self.player_artwork_image = QImage()

        layout.addWidget(self.player_container, 1)
        return page

    def build_player_bar(self):
        bar = QFrame()
        bar.setObjectName("playerBar")
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(14, 4, 14, 4)
        layout.setSpacing(2)

        self.player_timeline_row = QWidget()
        self.player_timeline_row.setObjectName("playerTimelineRow")
        self.player_timeline_row.setStyleSheet("background: transparent;")
        timeline = QHBoxLayout(self.player_timeline_row)
        timeline.setContentsMargins(0, 0, 0, 0)
        timeline.setSpacing(10)
        self.elapsed_label = QLabel("0:00:00")
        self.elapsed_label.setObjectName("playerElapsedLabel")
        self.elapsed_label.setMinimumWidth(58)
        timeline.addWidget(self.elapsed_label)
        self.seek_slider = SeekSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setObjectName("playerSeekSlider")
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setEnabled(False)
        self.seek_slider.seekRequested.connect(self.seek_current_media)
        timeline.addWidget(self.seek_slider, 1)
        self.duration_label = QLabel("0:00:00")
        self.duration_label.setObjectName("playerDurationLabel")
        self.duration_label.setMinimumWidth(58)
        self.duration_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        timeline.addWidget(self.duration_label)

        self.player_controls_row = QWidget()
        self.player_controls_row.setObjectName("playerControlStrip")
        self.player_controls_row.setStyleSheet("background: transparent;")
        controls = QHBoxLayout(self.player_controls_row)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(14)

        left_controls = QWidget()
        left_controls.setStyleSheet("background: transparent;")
        left_layout = QHBoxLayout(left_controls)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        self.player_cover = ClickableArtworkLabel("♫")
        self.player_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.player_cover.setFixedSize(128, 72)
        self.player_cover.setObjectName("playerCover")
        self.player_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.player_cover.setAccessibleName("Toggle fullscreen player")
        self.player_cover.setToolTip("Toggle fullscreen player")
        self.player_cover.clicked.connect(self.toggle_fullscreen)
        left_layout.addWidget(self.player_cover)

        metadata = QVBoxLayout()
        metadata.setContentsMargins(0, 0, 0, 0)
        metadata.setSpacing(2)
        self.player_title = ClickableElidedLabel("Nothing playing")
        self.player_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        self.player_title.setToolTip("Nothing playing")
        self.player_title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.player_title.setAccessibleName("Toggle fullscreen player")
        self.player_title.clicked.connect(self.toggle_fullscreen)
        self.player_subtitle = ClickableArtworkLabel("")
        self.player_subtitle.setObjectName("muted")
        self.player_subtitle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.player_subtitle.setAccessibleName("Toggle fullscreen player")
        self.player_subtitle.setToolTip("Toggle fullscreen player")
        self.player_subtitle.clicked.connect(self.toggle_fullscreen)
        metadata.addWidget(self.player_title)
        metadata.addWidget(self.player_subtitle)
        left_layout.addLayout(metadata, 1)
        controls.addWidget(left_controls, 1)

        center_controls = QHBoxLayout()
        center_controls.setContentsMargins(0, 0, 0, 0)
        center_controls.setSpacing(6)
        self.shuffle_button = QPushButton()
        self.shuffle_button.setObjectName("playerControlButton")
        self.shuffle_button.setFixedSize(34, 34)
        self.shuffle_button.setAccessibleName("Shuffle")
        self.shuffle_button.setToolTip("Shuffle")
        self.shuffle_button.setIconSize(QSize(20, 20))
        self.shuffle_button.setEnabled(False)
        self.shuffle_button.setCheckable(True)
        self.shuffle_button.toggled.connect(self.toggle_shuffle)
        center_controls.addWidget(self.shuffle_button)
        self.previous_button = QPushButton()
        self.previous_button.setObjectName("playerControlButton")
        self.previous_button.setFixedSize(34, 34)
        self.previous_button.setIcon(
            QIcon(create_transport_icon("previous"))
        )
        self.previous_button.setIconSize(QSize(20, 20))
        self.previous_button.setAccessibleName("Previous")
        self.previous_button.setToolTip("Previous")
        self.previous_button.setEnabled(False)
        self.previous_button.clicked.connect(self.previous_track)
        center_controls.addWidget(self.previous_button)
        self.play_button = PlayerMainButton("▶")
        self.play_button.setObjectName("playerMainButton")
        self.play_button.setEnabled(False)
        self.play_button.setFixedSize(52, 52)
        self.play_button.setAccessibleName("Play")
        self.play_button.setToolTip("Play")
        self.play_button.clicked.connect(self.toggle_playback)
        center_controls.addWidget(self.play_button)
        self.next_button = QPushButton()
        self.next_button.setObjectName("playerControlButton")
        self.next_button.setFixedSize(34, 34)
        self.next_button.setIcon(QIcon(create_transport_icon("next")))
        self.next_button.setIconSize(QSize(20, 20))
        self.next_button.setAccessibleName("Next")
        self.next_button.setToolTip("Next")
        self.next_button.setEnabled(False)
        self.next_button.clicked.connect(self.next_track)
        center_controls.addWidget(self.next_button)
        self.repeat_button = QPushButton()
        self.repeat_button.setObjectName("playerControlButton")
        self.repeat_button.setFixedSize(34, 34)
        self.repeat_button.setIconSize(QSize(20, 20))
        self.repeat_button.setAccessibleName("Repeat off")
        self.repeat_button.setToolTip("Repeat off")
        self.repeat_button.setEnabled(False)
        self.repeat_button.clicked.connect(self.toggle_repeat)
        center_controls.addWidget(self.repeat_button)
        controls.addLayout(center_controls)

        self.stop_button = QPushButton("Stop")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_playback)
        self.stop_button.hide()

        right_controls = QHBoxLayout()
        right_controls.setContentsMargins(0, 0, 0, 0)
        right_controls.setSpacing(6)
        self.volume_button = QPushButton()
        self.volume_button.setObjectName("playerControlButton")
        self.volume_button.setFixedSize(32, 34)
        self.volume_button.setIconSize(QSize(22, 22))
        self.volume_button.setIcon(QIcon(create_volume_icon(70)))
        self.volume_button.setProperty("volumeIconState", "medium")
        self.volume_button.setAccessibleName("Mute")
        self.volume_button.setToolTip("Mute")
        self.volume_button.clicked.connect(self.toggle_volume_mute)
        right_controls.addWidget(self.volume_button)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setEnabled(True)
        self.volume_slider.setFixedWidth(132)
        self.volume_slider.setSingleStep(1)
        self.volume_slider.setPageStep(10)
        self.volume_slider.setTracking(True)
        self.volume_apply_timer = QTimer(self)
        self.volume_apply_timer.setSingleShot(True)
        self.volume_apply_timer.setInterval(40)
        self.volume_apply_timer.timeout.connect(self.apply_pending_volume)
        self.volume_slider.valueChanged.connect(self.set_playback_volume)
        self.volume_slider.sliderReleased.connect(self.apply_pending_volume)
        right_controls.addWidget(self.volume_slider)

        self.source_button = QPushButton("↗")
        self.source_button.setObjectName("playerControlButton")
        self.source_button.setFixedSize(34, 34)
        self.source_button.setAccessibleName("Open source")
        self.source_button.setToolTip("Open source")
        self.source_button.setEnabled(False)
        self.source_button.clicked.connect(self.open_source_page)
        right_controls.addWidget(self.source_button)
        self.source_button.hide()
        self.expand_button = QPushButton("⤢")
        self.expand_button.setObjectName("playerControlButton")
        self.expand_button.setFixedSize(34, 34)
        self.expand_button.setAccessibleName("Expand player")
        self.expand_button.setToolTip("Expand player")
        self.expand_button.setEnabled(False)
        self.expand_button.clicked.connect(self.show_player_page)
        right_controls.addWidget(self.expand_button)
        self.expand_button.hide()
        self.fullscreen_button = QPushButton("⛶")
        self.fullscreen_button.setObjectName("playerControlButton")
        self.fullscreen_button.setFixedSize(34, 34)
        self.fullscreen_button.setText("")
        self.fullscreen_button.setIcon(
            QIcon(create_frame_icon("fullscreen"))
        )
        self.fullscreen_button.setIconSize(QSize(22, 22))
        self.fullscreen_button.setAccessibleName("Fullscreen")
        self.fullscreen_button.setToolTip("Fullscreen")
        self.fullscreen_button.setEnabled(True)
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        right_controls.addWidget(self.fullscreen_button)
        self.picture_in_picture_button = QPushButton()
        self.picture_in_picture_button.setObjectName("playerControlButton")
        self.picture_in_picture_button.setFixedSize(34, 34)
        self.picture_in_picture_button.setIcon(
            QIcon(create_frame_icon("pip"))
        )
        self.picture_in_picture_button.setIconSize(QSize(22, 22))
        self.picture_in_picture_button.setAccessibleName("Mini player")
        self.picture_in_picture_button.setToolTip("Mini player (Ctrl+M)")
        self.picture_in_picture_button.clicked.connect(
            self.toggle_mini_player
        )
        right_controls.addWidget(self.picture_in_picture_button)
        self.player_more_button = QPushButton()
        self.player_more_button.setObjectName("playerControlButton")
        self.player_more_button.setFixedSize(34, 34)
        self.player_more_button.setIcon(
            QIcon(create_frame_icon("more"))
        )
        self.player_more_button.setIconSize(QSize(30, 30))
        self.player_more_button.setAccessibleName("More")
        self.player_more_button.setToolTip("More")
        self.player_more_button.clicked.connect(self.open_player_menu)
        right_controls.addWidget(self.player_more_button)
        right_controls_widget = QWidget()
        right_controls_widget.setStyleSheet("background: transparent;")
        right_layout = QHBoxLayout(right_controls_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addStretch(1)
        right_layout.addLayout(right_controls)
        controls.addWidget(right_controls_widget, 1)
        layout.addWidget(self.player_timeline_row)
        layout.addWidget(self.player_controls_row)
        bar.setFixedHeight(104)
        self.update_player_transport_icons()
        return bar

    def build_downloader_page(self):
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(26, 22, 24, 18)
        layout.setSpacing(14)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel("Downloader")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        heading.addWidget(title)
        subtitle = QLabel(
            "Save videos and playlists for offline viewing."
        )
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        header.addStretch(1)
        open_folder_button = QPushButton("Open save folder")
        open_folder_button.setToolTip(
            "Open the folder where completed downloads are saved"
        )
        open_folder_button.clicked.connect(self.open_download_folder)
        header.addWidget(open_folder_button)
        layout.addLayout(header)

        panel = QFrame()
        panel.setObjectName("surfacePanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 18, 18, 18)
        panel_layout.setSpacing(12)

        prompt = QLabel("Download from a link")
        prompt.setObjectName("downloadSectionTitle")
        panel_layout.addWidget(prompt)
        description = QLabel(
            "Paste a public link from a site supported by yt-dlp, or a direct "
            "MP4, WebM, or non-DRM HLS/DASH link, to inspect available formats. "
            "YouTube downloads are disabled; use the embedded player instead. "
            "Support varies by source; no downloader works with every site. "
            "Download only media you own, have a license for, or whose "
            "creator or platform permits downloading. A public link alone "
            "doesn't grant permission. KielPlay won't bypass DRM, paywalls, "
            "sign-in requirements, or access-denied responses."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        panel_layout.addWidget(description)

        url_row = QHBoxLayout()
        url_row.setSpacing(10)
        self.download_url_input = QLineEdit()
        self.download_url_input.setPlaceholderText("Paste a video or playlist link")
        self.download_url_input.setAccessibleName("Media link")
        self.download_url_input.returnPressed.connect(self.fetch_download_formats)
        self.download_url_input.textChanged.connect(
            self.invalidate_download_formats
        )
        url_row.addWidget(self.download_url_input, 1)
        self.paste_link_button = QPushButton("Paste & inspect")
        self.paste_link_button.setToolTip(
            "Paste a link from the clipboard and inspect its formats"
        )
        self.paste_link_button.clicked.connect(self.paste_download_link)
        url_row.addWidget(self.paste_link_button)
        self.fetch_formats_button = QPushButton("Extract formats")
        self.fetch_formats_button.clicked.connect(self.fetch_download_formats)
        url_row.addWidget(self.fetch_formats_button)
        panel_layout.addLayout(url_row)

        format_row = QHBoxLayout()
        format_label = QLabel("Format")
        format_label.setObjectName("muted")
        format_row.addWidget(format_label)
        self.download_format_combo = QComboBox()
        self.download_format_combo.setEnabled(False)
        self.download_format_combo.setMinimumWidth(220)
        format_row.addWidget(self.download_format_combo, 1)
        self.add_download_button = QPushButton("Download")
        self.add_download_button.setObjectName("primaryButton")
        self.add_download_button.setToolTip(
            "Start downloading the selected format; it will queue behind any active download"
        )
        self.add_download_button.setEnabled(False)
        self.add_download_button.clicked.connect(self.queue_selected_download)
        format_row.addWidget(self.add_download_button)
        panel_layout.addLayout(format_row)

        self.download_status_label = QLabel("Ready")
        self.download_status_label.setObjectName("downloadStatus")
        self.download_status_label.setWordWrap(True)
        panel_layout.addWidget(self.download_status_label)
        layout.addWidget(panel)

        destination_panel = QFrame()
        destination_panel.setObjectName("downloadDestinationPanel")
        destination_row = QHBoxLayout(destination_panel)
        destination_row.setContentsMargins(16, 12, 16, 12)
        destination_row.setSpacing(10)
        destination_title = QLabel("Save location")
        destination_title.setObjectName("downloadSectionTitle")
        destination_title.setStyleSheet(
            "font-size: 14px; font-weight: 700;"
        )
        destination_row.addWidget(destination_title)
        self.download_folder_label = QLabel(str(self.download_folder))
        self.download_folder_label.setObjectName("muted")
        self.download_folder_label.setToolTip(str(self.download_folder))
        self.download_folder_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        destination_row.addWidget(self.download_folder_label, 1)
        choose_folder_button = QPushButton("Choose folder")
        choose_folder_button.setToolTip("Change the download destination")
        choose_folder_button.clicked.connect(self.choose_download_folder)
        destination_row.addWidget(choose_folder_button)
        layout.addWidget(destination_panel)

        queue_panel = QFrame()
        queue_panel.setObjectName("surfacePanel")
        queue_layout = QVBoxLayout(queue_panel)
        queue_layout.setContentsMargins(16, 14, 16, 14)
        queue_layout.setSpacing(10)
        queue_header = QHBoxLayout()
        queue_title = QLabel("Download queue")
        queue_title.setObjectName("downloadSectionTitle")
        queue_header.addWidget(queue_title)
        queue_header.addStretch(1)
        self.download_queue_count = QLabel("0 queued")
        self.download_queue_count.setObjectName("downloadQueueCount")
        queue_header.addWidget(self.download_queue_count)
        queue_layout.addLayout(queue_header)

        self.download_queue_list = QListWidget()
        self.download_queue_list.setObjectName("downloadQueueList")
        self.download_queue_list.setMinimumHeight(140)
        self.download_queue_list.setWordWrap(True)
        self.download_queue_list.setTextElideMode(
            Qt.TextElideMode.ElideNone
        )
        self.download_queue_list.setSpacing(2)
        self.download_queue_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        queue_layout.addWidget(self.download_queue_list, 1)

        progress_panel = QWidget()
        progress_panel.setObjectName("downloadProgressPanel")
        progress_row = QVBoxLayout(progress_panel)
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(6)
        self.download_progress_label = QLabel("No active download")
        self.download_progress_label.setObjectName("muted")
        progress_row.addWidget(self.download_progress_label)
        self.download_progress_bar = QProgressBar()
        self.download_progress_bar.setAccessibleName("Download progress")
        self.download_progress_bar.setRange(0, 100)
        self.download_progress_bar.setValue(0)
        self.download_progress_bar.setTextVisible(False)
        progress_row.addWidget(self.download_progress_bar, 1)
        queue_layout.addWidget(progress_panel)
        layout.addWidget(queue_panel, 1)
        self.update_download_queue_count()
        scroll_area.setWidget(content)
        page_layout.addWidget(scroll_area)
        return page

    def build_downloaded_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 22, 24, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel("Downloaded")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        heading.addWidget(title)
        subtitle = QLabel(
            "Your downloaded videos and music, ready to play offline."
        )
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)

        self.downloaded_refresh_button = QPushButton("Refresh")
        self.downloaded_refresh_button.clicked.connect(
            self.refresh_downloaded_media
        )
        header.addWidget(self.downloaded_refresh_button)
        open_folder_button = QPushButton("Open save folder")
        open_folder_button.clicked.connect(self.open_download_folder)
        header.addWidget(open_folder_button)
        layout.addLayout(header)

        summary = QHBoxLayout()
        summary.setContentsMargins(0, 0, 0, 0)
        self.downloaded_status_label = QLabel("Scanning downloaded media…")
        self.downloaded_status_label.setObjectName("muted")
        self.downloaded_status_label.setWordWrap(True)
        self.downloaded_status_label.hide()
        self.downloaded_count_label = QLabel("0 items")
        self.downloaded_count_label.setObjectName("downloadedCount")
        summary.addWidget(self.downloaded_count_label)
        summary.addStretch(1)
        summary.addWidget(self.downloaded_status_label)
        layout.addLayout(summary)

        self.downloaded_media_list = QListWidget()
        self.downloaded_media_list.setObjectName("downloadedMediaList")
        self.downloaded_media_list.setFrameShape(QFrame.Shape.NoFrame)
        self.downloaded_media_list.setAlternatingRowColors(True)
        self.downloaded_media_list.setSpacing(3)
        self.downloaded_media_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        self.downloaded_media_list.itemDoubleClicked.connect(
            self.play_downloaded_item
        )
        layout.addWidget(self.downloaded_media_list, 1)
        return page

    def build_video_library_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Video")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        header.addWidget(title)
        self.video_library_tabs = {}
        for label in ("All videos", "Video folders"):
            button = QPushButton(label)
            button.setObjectName("libraryTab")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, selected=label:
                self.set_video_library_tab(selected)
            )
            self.video_library_tabs[label] = button
            header.addWidget(button)
        self.video_library_tabs["All videos"].setChecked(True)
        header.addStretch(1)

        self.video_library_refresh_button = QPushButton("Refresh")
        self.video_library_refresh_button.clicked.connect(
            self.refresh_video_library
        )
        self.video_library_refresh_button.hide()
        header.addWidget(self.video_library_refresh_button)
        self.video_library_add_folder_button = QPushButton("Add folder")
        self.video_library_add_folder_button.clicked.connect(
            lambda: self.add_video_library_folder()
        )
        header.addWidget(self.video_library_add_folder_button)
        layout.addLayout(header)

        browser_controls = QHBoxLayout()
        self.video_library_play_button = QPushButton("▶  Play all")
        self.video_library_play_button.setObjectName("libraryPrimaryButton")
        self.video_library_play_button.clicked.connect(
            self.play_all_video_library_items
        )
        browser_controls.addWidget(self.video_library_play_button)
        self.video_library_count_label = QLabel("0 videos")
        self.video_library_count_label.setObjectName("muted")
        self.video_library_count_label.hide()
        browser_controls.addWidget(self.video_library_count_label)
        browser_controls.addStretch(1)
        self.video_library_search_input = QLineEdit()
        self.video_library_search_input.setPlaceholderText(
            "Search video titles and file names"
        )
        self.video_library_search_input.textChanged.connect(
            self.render_video_library_items
        )
        self.video_library_search_input.setClearButtonEnabled(True)
        self.video_library_search_input.setToolTip(
            "Search videos (Ctrl+F)"
        )
        self.video_library_search_input.hide()
        browser_controls.addWidget(self.video_library_search_input, 1)
        self.video_library_search_shortcut = QShortcut(
            QKeySequence.StandardKey.Find,
            page,
        )
        self.video_library_search_shortcut.activated.connect(
            self.focus_video_library_search
        )
        self.video_library_refresh_shortcut = QShortcut(
            QKeySequence("F5"),
            page,
        )
        self.video_library_refresh_shortcut.activated.connect(
            self.refresh_video_library
        )
        sort_label = QLabel("Sort by:")
        sort_label.setObjectName("muted")
        browser_controls.addWidget(sort_label)
        self.video_library_sort_combo = LibraryFilterComboBox()
        self.video_library_sort_combo.setObjectName("libraryFilter")
        self.video_library_sort_combo.addItems([
            "Name A–Z",
            "Name Z–A",
            "Newest first",
            "Oldest first",
            "Duration",
        ])
        self.video_library_sort_combo.currentTextChanged.connect(
            self.render_video_library_items
        )
        browser_controls.addWidget(self.video_library_sort_combo)
        layout.addLayout(browser_controls)

        self.video_library_selection_toolbar = QWidget()
        self.video_library_selection_toolbar.setObjectName(
            "videoSelectionToolbar"
        )
        selection_layout = QHBoxLayout(self.video_library_selection_toolbar)
        selection_layout.setContentsMargins(8, 4, 8, 4)
        self.video_select_all_checkbox = SelectionCheckBox()
        self.video_select_all_checkbox.setObjectName(
            "videoSelectAllCheckbox"
        )
        self.video_select_all_checkbox.setAccessibleName(
            "Select all visible videos"
        )
        self.video_select_all_checkbox.setToolTip(
            "Select all visible videos"
        )
        self.video_select_all_checkbox.toggled.connect(
            self.select_all_visible_videos
        )
        selection_layout.addWidget(self.video_select_all_checkbox)
        self.video_selection_count_label = QLabel("0 videos selected")
        self.video_selection_count_label.setObjectName("muted")
        selection_layout.addWidget(self.video_selection_count_label)
        video_separator = QLabel("•")
        video_separator.setObjectName("muted")
        selection_layout.addWidget(video_separator)
        self.video_clear_selection_button = QPushButton("Clear")
        self.video_clear_selection_button.setObjectName(
            "selectionClearButton"
        )
        self.video_clear_selection_button.clicked.connect(
            self.clear_video_selection
        )
        selection_layout.addWidget(self.video_clear_selection_button)
        selection_layout.addStretch(1)
        self.video_play_selected_button = QPushButton("▶  Play")
        self.video_play_selected_button.setObjectName("primaryButton")
        self.video_play_selected_button.clicked.connect(
            self.play_selected_video_library_items
        )
        selection_layout.addWidget(self.video_play_selected_button)
        self.video_queue_next_button = QPushButton("Play next")
        self.video_queue_next_button.clicked.connect(
            self.queue_selected_video_library_items_next
        )
        selection_layout.addWidget(self.video_queue_next_button)
        self.video_clipchamp_button = QPushButton("Edit with Clipchamp")
        self.video_clipchamp_button.clicked.connect(
            self.edit_selected_video_with_clipchamp
        )
        selection_layout.addWidget(self.video_clipchamp_button)
        self.video_add_to_playlist_button = QPushButton("Add to")
        self.video_add_to_playlist_button.clicked.connect(
            self.add_video_selection_to_playlist
        )
        selection_layout.addWidget(self.video_add_to_playlist_button)
        self.video_properties_button = QPushButton("ⓘ  Properties")
        self.video_properties_button.clicked.connect(
            self.show_selected_video_properties
        )
        selection_layout.addWidget(self.video_properties_button)
        self.video_library_selection_toolbar.hide()
        layout.addWidget(self.video_library_selection_toolbar)

        self.video_library_status_label = QLabel("")
        self.video_library_status_label.setObjectName("muted")
        self.video_library_status_label.setWordWrap(True)
        layout.addWidget(self.video_library_status_label)

        self.video_library_folder_detail_header = QWidget()
        folder_detail_layout = QVBoxLayout(
            self.video_library_folder_detail_header
        )
        folder_detail_layout.setContentsMargins(0, 0, 0, 0)
        folder_detail_layout.setSpacing(4)
        self.video_library_folder_breadcrumb = QPushButton(
            "Video folders"
        )
        self.video_library_folder_breadcrumb.setObjectName(
            "videoFolderBreadcrumb"
        )
        self.video_library_folder_breadcrumb.clicked.connect(
            self.back_to_video_library_folders
        )
        folder_detail_layout.addWidget(
            self.video_library_folder_breadcrumb,
            0,
            Qt.AlignmentFlag.AlignLeft,
        )
        self.video_library_folder_title = QLabel()
        self.video_library_folder_title.setStyleSheet(
            "font-size: 30px; font-weight: 700;"
        )
        folder_detail_layout.addWidget(self.video_library_folder_title)
        self.video_library_folder_detail_header.hide()
        layout.addWidget(self.video_library_folder_detail_header)

        self.video_library_stack = QStackedWidget()
        self.video_library_empty_label = QLabel(
            "No local videos found.\nAdd video folders in Settings, then refresh."
        )
        self.video_library_empty_label.setObjectName("muted")
        self.video_library_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_library_empty_label.setMinimumHeight(140)
        self.video_library_results_stack = QStackedWidget()
        self.video_library_results_stack.addWidget(
            self.video_library_empty_label
        )
        self.video_library_list = VideoLibraryList()
        self.video_library_list.setObjectName("videoLibraryList")
        self.video_library_list.setViewMode(QListView.ViewMode.IconMode)
        self.video_library_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.video_library_list.setMovement(QListView.Movement.Static)
        self.video_library_list.setWrapping(True)
        self.video_library_list.setGridSize(QSize(238, 198))
        self.video_library_list.setIconSize(QSize(216, 122))
        self.video_library_list.setSpacing(2)
        self.video_library_list.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection
        )
        self.video_library_card_delegate = VideoLibraryCardDelegate(
            self.video_library_list
        )
        self.video_library_list.setItemDelegate(
            self.video_library_card_delegate
        )
        self.video_library_list.itemPlayRequested.connect(
            self.play_video_library_item_from_row
        )
        self.video_library_list.itemMoreRequested.connect(
            self.show_video_library_context_menu
        )
        self.video_library_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.video_library_list.customContextMenuRequested.connect(
            self.show_video_library_context_menu
        )
        self.video_library_list.currentItemChanged.connect(
            self.update_video_library_actions
        )
        self.video_library_list.itemSelectionChanged.connect(
            self.update_video_library_selection_toolbar
        )
        self.video_library_list.verticalScrollBar().valueChanged.connect(
            lambda _value: QTimer.singleShot(
                0, self.request_visible_video_metadata
            )
        )
        self.video_library_results_stack.addWidget(self.video_library_list)
        self.video_library_stack.addWidget(self.video_library_results_stack)

        self.video_library_folders_list = SmoothScrollListWidget()
        self.video_library_folders_list.setObjectName(
            "videoLibraryFoldersGrid"
        )
        self.video_library_folders_list.setViewMode(
            QListView.ViewMode.IconMode
        )
        self.video_library_folders_list.setResizeMode(
            QListView.ResizeMode.Adjust
        )
        self.video_library_folders_list.setMovement(
            QListView.Movement.Static
        )
        self.video_library_folders_list.setWrapping(True)
        self.video_library_folders_list.setGridSize(QSize(194, 168))
        self.video_library_folders_list.setSpacing(0)
        self.video_library_folders_list.setItemAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.video_library_folders_list.setFrameShape(
            QFrame.Shape.NoFrame
        )
        self.video_library_folders_list.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection
        )
        self.video_library_folders_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.video_library_folders_list.setMouseTracking(True)
        self.video_library_folders_list.viewport().setMouseTracking(True)
        self.video_library_folders_list.itemClicked.connect(
            self.open_video_library_folder_from_row
        )
        self.video_library_folders_empty_label = QLabel(
            "No folders found in your video libraries.\nAdd or refresh a video folder to browse its contents."
        )
        self.video_library_folders_empty_label.setObjectName("muted")
        self.video_library_folders_empty_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        folders_page = QWidget()
        folders_layout = QVBoxLayout(folders_page)
        folders_layout.setContentsMargins(0, 0, 0, 0)
        folders_layout.setSpacing(10)
        self.video_library_folders_root_label = QLabel()
        self.video_library_folders_root_label.setObjectName(
            "videoLibraryFolderRoot"
        )
        folders_layout.addWidget(self.video_library_folders_root_label)
        folders_layout.addWidget(self.video_library_folders_empty_label)
        folders_layout.addWidget(self.video_library_folders_list, 1)
        self.video_library_stack.addWidget(folders_page)
        self.refresh_video_library_folder_view()
        layout.addWidget(self.video_library_stack, 1)
        self.video_library_play_button.setEnabled(False)
        return page

    def build_music_album_detail_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        navigation = QHBoxLayout()
        self.music_album_back_button = QPushButton("←  Back to albums")
        self.music_album_back_button.setObjectName("playlistHeaderAction")
        self.music_album_back_button.clicked.connect(
            lambda: self.set_music_library_tab("Albums")
        )
        navigation.addWidget(self.music_album_back_button)
        navigation.addStretch(1)
        layout.addLayout(navigation)

        hero = QFrame()
        hero.setObjectName("surfacePanel")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(18, 18, 18, 18)
        hero_layout.setSpacing(20)

        self.music_album_detail_cover = QLabel()
        self.music_album_detail_cover.setObjectName("playlistCardCover")
        self.music_album_detail_cover.setFixedSize(230, 230)
        self.music_album_detail_cover.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        hero_layout.addWidget(self.music_album_detail_cover)

        information = QVBoxLayout()
        information.setSpacing(8)
        self.music_album_detail_title = QLabel()
        self.music_album_detail_title.setStyleSheet(
            "font-size: 34px; font-weight: 800; background: transparent;"
        )
        self.music_album_detail_title.setWordWrap(True)
        information.addWidget(self.music_album_detail_title)
        self.music_album_detail_artist = QLabel()
        self.music_album_detail_artist.setStyleSheet(
            "font-size: 19px; background: transparent;"
        )
        information.addWidget(self.music_album_detail_artist)
        self.music_album_detail_summary = QLabel()
        self.music_album_detail_summary.setObjectName("muted")
        self.music_album_detail_summary.setWordWrap(True)
        information.addWidget(self.music_album_detail_summary)
        information.addSpacing(8)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.music_album_play_button = QPushButton("▷  Play all")
        self.music_album_play_button.setObjectName("primaryButton")
        self.music_album_play_button.clicked.connect(
            lambda: self.play_music_album()
        )
        actions.addWidget(self.music_album_play_button)
        self.music_album_shuffle_button = QPushButton("⤨  Shuffle and play")
        self.music_album_shuffle_button.clicked.connect(
            lambda: self.play_music_album(shuffle=True)
        )
        actions.addWidget(self.music_album_shuffle_button)
        self.music_album_add_button = QPushButton("+  Add to")
        self.music_album_add_button.clicked.connect(
            self.show_music_album_add_menu
        )
        actions.addWidget(self.music_album_add_button)
        self.music_album_edit_button = QPushButton("✎  Edit info")
        self.music_album_edit_button.clicked.connect(
            self.edit_music_album_info
        )
        actions.addWidget(self.music_album_edit_button)
        actions.addStretch(1)
        information.addLayout(actions)
        information.addStretch(1)
        hero_layout.addLayout(information, 1)
        layout.addWidget(hero)

        track_header = QWidget()
        track_header.setObjectName("musicColumnHeader")
        track_header_layout = QHBoxLayout(track_header)
        track_header_layout.setContentsMargins(52, 4, 8, 4)
        track_header_layout.setSpacing(8)
        for label, stretch in (
            ("Title", 3),
            ("Artist", 2),
            ("Year", 1),
            ("Album", 2),
            ("Duration", 1),
        ):
            column = QLabel(label)
            column.setObjectName("muted")
            track_header_layout.addWidget(column, stretch)
        layout.addWidget(track_header)

        self.music_album_detail_tracks = SmoothScrollListWidget()
        self.music_album_detail_tracks.setObjectName("musicLibraryList")
        self.music_album_detail_tracks.setFrameShape(QFrame.Shape.NoFrame)
        self.music_album_detail_tracks.setAlternatingRowColors(True)
        self.music_album_detail_tracks.setSpacing(2)
        self.music_album_detail_tracks.setSelectionMode(
            QListWidget.SelectionMode.NoSelection
        )
        self.music_album_detail_tracks.itemDoubleClicked.connect(
            self.play_music_album_track_from_row
        )
        layout.addWidget(self.music_album_detail_tracks, 1)
        return page

    def build_music_library_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 20, 24, 16)
        layout.setSpacing(10)

        self.music_library_header_widget = QWidget()
        header = QHBoxLayout(self.music_library_header_widget)
        header.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Music")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        header.addWidget(title)
        self.music_library_tabs = {}
        for label in ("Songs", "Albums", "Artists"):
            button = QPushButton(label)
            button.setObjectName("libraryTab")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, selected=label:
                self.set_music_library_tab(selected)
            )
            self.music_library_tabs[label] = button
            header.addWidget(button)
        self.music_library_tabs["Songs"].setChecked(True)
        header.addStretch(1)

        self.music_library_refresh_button = QPushButton("Refresh")
        self.music_library_refresh_button.clicked.connect(
            self.refresh_music_library
        )
        self.music_library_refresh_button.hide()
        header.addWidget(self.music_library_refresh_button)
        self.music_library_add_folder_button = QPushButton("Add folder")
        self.music_library_add_folder_button.clicked.connect(
            lambda: self.add_music_library_folder()
        )
        header.addWidget(self.music_library_add_folder_button)
        layout.addWidget(self.music_library_header_widget)

        self.music_library_browser_controls_widget = QWidget()
        browser_controls = QHBoxLayout(
            self.music_library_browser_controls_widget
        )
        browser_controls.setContentsMargins(0, 0, 0, 0)
        self.music_shuffle_button = QPushButton("Shuffle and play")
        self.music_shuffle_button.setObjectName("libraryPrimaryButton")
        self.music_shuffle_button.clicked.connect(self.shuffle_music_library)
        browser_controls.addWidget(self.music_shuffle_button)
        self.music_library_count_label = QLabel("0 songs")
        self.music_library_count_label.setObjectName("muted")
        self.music_library_count_label.hide()
        browser_controls.addWidget(self.music_library_count_label)
        browser_controls.addStretch(1)
        self.music_search_input = QLineEdit()
        self.music_search_input.setPlaceholderText(
            "Search title, artist, album, or file name"
        )
        self.music_search_input.textChanged.connect(
            self.render_music_library_items
        )
        self.music_search_input.setClearButtonEnabled(True)
        self.music_search_input.setToolTip("Search music (Ctrl+F)")
        self.music_search_input.hide()
        browser_controls.addWidget(self.music_search_input, 1)
        self.music_search_shortcut = QShortcut(
            QKeySequence.StandardKey.Find,
            page,
        )
        self.music_search_shortcut.activated.connect(
            self.focus_music_library_search
        )
        self.music_refresh_shortcut = QShortcut(
            QKeySequence("F5"),
            page,
        )
        self.music_refresh_shortcut.activated.connect(
            self.refresh_music_library
        )
        sort_label = QLabel("Sort by:")
        sort_label.setObjectName("muted")
        browser_controls.addWidget(sort_label)
        self.music_sort_combo = LibraryFilterComboBox()
        self.music_sort_combo.setObjectName("libraryFilter")
        self.music_sort_combo.addItems([
            "A–Z",
            "Z–A",
            "Artist",
            "Recently added",
        ])
        self.music_sort_combo.setFixedWidth(145)
        self.music_sort_combo.currentTextChanged.connect(
            self.render_music_library_items
        )
        browser_controls.addWidget(self.music_sort_combo)
        genre_label = QLabel("Genre:")
        genre_label.setObjectName("muted")
        browser_controls.addWidget(genre_label)
        self.music_genre_combo = LibraryFilterComboBox()
        self.music_genre_combo.setObjectName("libraryFilter")
        self.music_genre_combo.addItem("All genres")
        self.music_genre_combo.setFixedWidth(130)
        self.music_genre_combo.currentTextChanged.connect(
            self.render_music_library_items
        )
        browser_controls.addWidget(self.music_genre_combo)
        self.music_group_combo = QComboBox()
        self.music_group_combo.addItems(
            ["No grouping", "Artist", "Album", "Genre"]
        )
        self.music_group_combo.currentTextChanged.connect(
            self.render_music_library_items
        )
        self.music_group_combo.hide()
        layout.addWidget(self.music_library_browser_controls_widget)

        self.music_selection_toolbar = QWidget()
        self.music_selection_toolbar.setObjectName(
            "musicSelectionToolbar"
        )
        selection_layout = QHBoxLayout(self.music_selection_toolbar)
        selection_layout.setContentsMargins(8, 4, 8, 4)
        self.music_select_all_checkbox = SelectionCheckBox()
        self.music_select_all_checkbox.setObjectName(
            "musicSelectAllCheckbox"
        )
        self.music_select_all_checkbox.setAccessibleName(
            "Select all visible songs"
        )
        self.music_select_all_checkbox.setToolTip(
            "Select all visible songs"
        )
        self.music_select_all_checkbox.toggled.connect(
            self.select_all_visible_music
        )
        selection_layout.addWidget(self.music_select_all_checkbox)
        self.music_selection_count_label = QLabel("0 items selected")
        self.music_selection_count_label.setObjectName("muted")
        selection_layout.addWidget(self.music_selection_count_label)
        music_separator = QLabel("•")
        music_separator.setObjectName("muted")
        selection_layout.addWidget(music_separator)
        self.music_clear_selection_button = QPushButton("Clear")
        self.music_clear_selection_button.setObjectName(
            "selectionClearButton"
        )
        self.music_clear_selection_button.clicked.connect(
            self.clear_music_selection
        )
        selection_layout.addWidget(self.music_clear_selection_button)
        selection_layout.addStretch(1)
        self.music_play_selected_button = QPushButton("▶  Play")
        self.music_play_selected_button.setObjectName("primaryButton")
        self.music_play_selected_button.clicked.connect(
            self.play_selected_music
        )
        selection_layout.addWidget(self.music_play_selected_button)
        self.music_queue_next_button = QPushButton("Play next")
        self.music_queue_next_button.clicked.connect(
            self.queue_selected_music_next
        )
        selection_layout.addWidget(self.music_queue_next_button)
        self.music_add_playlist_button = QPushButton("Add to")
        self.music_add_playlist_button.clicked.connect(
            self.add_music_selection_to_playlist
        )
        selection_layout.addWidget(self.music_add_playlist_button)
        self.music_selection_toolbar.hide()
        layout.addWidget(self.music_selection_toolbar)

        self.music_library_status_label = QLabel("")
        self.music_library_status_label.setObjectName("muted")
        self.music_library_status_label.setWordWrap(True)
        layout.addWidget(self.music_library_status_label)
        self.music_library_loading_widget = QWidget()
        loading_layout = QVBoxLayout(self.music_library_loading_widget)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(12)
        loading_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.music_library_spinner = LoadingSpinner()
        self.music_library_spinner.setFixedSize(40, 40)
        self.music_library_spinner.setAccessibleName(
            "Loading music library"
        )
        self.music_library_spinner.setToolTip("Loading music library")
        self.music_library_spinner.set_accent_color(
            self.theme_colors()["accent"]
        )
        loading_layout.addWidget(
            self.music_library_spinner,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        self.music_library_loading_label = QLabel(
            "Preparing your music library…"
        )
        self.music_library_loading_label.setObjectName(
            "musicLibraryLoadingLabel"
        )
        self.music_library_loading_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        loading_layout.addWidget(self.music_library_loading_label)
        self.music_library_loading_widget.setMinimumHeight(160)
        self.music_library_loading_widget.hide()
        layout.addWidget(self.music_library_loading_widget, 1)
        self.music_library_empty_label = QLabel(
            "No local music found.\nAdd music folders in Settings, then refresh."
        )
        self.music_library_empty_label.setObjectName("muted")
        self.music_library_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.music_library_empty_label.setMinimumHeight(140)
        self.music_library_header_row = self.build_music_library_column_header()
        self.music_library_header_row.hide()
        layout.addWidget(self.music_library_header_row)
        layout.addWidget(self.music_library_empty_label)
        self.music_library_list = SmoothScrollListWidget()
        self.music_library_list.setObjectName("musicLibraryList")
        self.music_library_list.setFrameShape(QFrame.Shape.NoFrame)
        self.music_library_list.setAlternatingRowColors(True)
        self.music_library_list.setSpacing(2)
        self.music_library_list.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection
        )
        self.music_library_list.itemDoubleClicked.connect(
            self.play_music_library_item_from_row
        )
        self.music_library_list.itemSelectionChanged.connect(
            self.update_music_selection_toolbar
        )
        self.music_library_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.music_library_list.customContextMenuRequested.connect(
            self.show_music_library_context_menu
        )
        self.music_library_list.hide()
        layout.addWidget(self.music_library_list, 1)
        self.music_album_grid = SmoothScrollListWidget()
        self.music_album_grid.setObjectName("musicAlbumGrid")
        self.music_album_grid.setViewMode(QListView.ViewMode.IconMode)
        self.music_album_grid.setFlow(QListView.Flow.LeftToRight)
        self.music_album_grid.setWrapping(True)
        self.music_album_grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.music_album_grid.setMovement(QListView.Movement.Static)
        self.music_album_grid.setItemAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.music_album_grid.setContentsMargins(0, 0, 0, 0)
        self.music_album_grid.setFrameShape(QFrame.Shape.NoFrame)
        self.music_album_grid.setSpacing(0)
        self.music_album_grid.setGridSize(QSize(234, 300))
        self.music_album_grid.verticalScrollBar().valueChanged.connect(
            lambda _value: QTimer.singleShot(
                0,
                self.request_visible_music_album_artwork,
            )
        )
        self.music_album_grid.hide()
        layout.addWidget(self.music_album_grid, 1)
        self.music_artist_scroll = SmoothScrollArea()
        self.music_artist_scroll.setObjectName("musicArtistScroll")
        self.music_artist_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.music_artist_scroll.setWidgetResizable(True)
        self.music_artist_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.music_artist_content = MusicArtistGridContent()
        self.music_artist_content.setObjectName("musicArtistContent")
        self.music_artist_content_layout = QVBoxLayout(
            self.music_artist_content
        )
        self.music_artist_content_layout.setContentsMargins(18, 12, 18, 16)
        self.music_artist_content_layout.setSpacing(10)
        self.music_artist_content.resized.connect(
            self.resize_music_artist_grid
        )
        self.music_artist_scroll.setWidget(self.music_artist_content)
        self.music_artist_scroll.hide()
        layout.addWidget(self.music_artist_scroll, 1)
        self.music_album_detail_widget = self.build_music_album_detail_page()
        self.music_album_detail_widget.hide()
        layout.addWidget(self.music_album_detail_widget, 1)
        self.media_library_cache_data = {}
        self.music_library_cache_warning = ""
        (
            self.music_library_entries,
            self.music_library_metadata,
        ) = self.load_music_library_cache()
        self.music_album_filter = ""
        self.music_album_view = False
        self.music_artist_view = False
        self.music_artist_filter = ""
        self.music_artist_cards = {}
        self.music_artist_columns = 0
        self.music_album_artwork_request_id = 0
        self.music_album_artwork_signals = {}
        self.music_album_artwork_targets = {}
        self.music_album_artwork_requests = {}
        self.music_album_artworks = {}
        self.music_album_cover_labels = {}
        self.music_metadata_pending = set()
        self.music_metadata_signals = {}
        self.music_list_items = {}
        self.music_library_scan_in_progress = False
        self.music_library_content_changed = False
        self.music_library_refresh_after_cached_render = False
        self.music_library_inaccessible = 0
        self.music_library_render_generation = 0
        self.music_library_render_state = None
        self.music_library_data_revision = 0
        self.music_library_rendered_key = None
        self.music_metadata_total = 0
        self.music_checked_paths = set()
        return page

    def build_music_library_column_header(self):
        header = QWidget()
        header.setObjectName("musicColumnHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(42, 4, 18, 4)
        row.setSpacing(10)
        columns = (
            ("Title", 3),
            ("Artist", 2),
            ("Album", 2),
            ("Year", 1),
            ("Genre", 2),
            ("Duration", 1),
        )
        for label, stretch in columns:
            column = QLabel(label)
            column.setObjectName("muted")
            row.addWidget(column, stretch)
        header.hide()
        return header

    def build_play_queue_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 22, 24, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel("Play Queue")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        heading.addWidget(title)
        subtitle = QLabel("Organize what you want to watch or listen to next.")
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)

        self.play_queue_count_label = QLabel("0 items")
        self.play_queue_count_label.setObjectName("playQueueCount")
        header.addWidget(self.play_queue_count_label)
        self.play_queue_play_all_button = QPushButton("Play all")
        self.play_queue_play_all_button.setObjectName("primaryButton")
        self.play_queue_play_all_button.clicked.connect(
            lambda: self.play_queue_item(0)
        )
        header.addWidget(self.play_queue_play_all_button)
        self.play_queue_clear_button = QPushButton("Clear queue")
        self.play_queue_clear_button.setToolTip(
            "Remove every item from the play queue"
        )
        self.play_queue_clear_button.clicked.connect(self.clear_play_queue)
        header.addWidget(self.play_queue_clear_button)
        layout.addLayout(header)

        self.play_queue_status_label = QLabel("")
        self.play_queue_status_label.setObjectName("muted")
        self.play_queue_status_label.setWordWrap(True)
        layout.addWidget(self.play_queue_status_label)

        queue_section_header = QHBoxLayout()
        queue_section_title = QLabel("Up next")
        queue_section_title.setObjectName("playQueueSectionTitle")
        queue_section_header.addWidget(queue_section_title)
        queue_section_header.addStretch(1)
        layout.addLayout(queue_section_header)

        self.play_queue_selection_toolbar = QWidget()
        self.play_queue_selection_toolbar.setObjectName(
            "playQueueSelectionToolbar"
        )
        selection_layout = QHBoxLayout(self.play_queue_selection_toolbar)
        selection_layout.setContentsMargins(8, 4, 8, 4)
        self.play_queue_select_all_checkbox = SelectionCheckBox()
        self.play_queue_select_all_checkbox.setObjectName(
            "playQueueSelectAllCheckbox"
        )
        self.play_queue_select_all_checkbox.setAccessibleName(
            "Select all queued items"
        )
        self.play_queue_select_all_checkbox.setToolTip(
            "Select all queued items"
        )
        self.play_queue_select_all_checkbox.toggled.connect(
            self.select_all_play_queue_items
        )
        selection_layout.addWidget(self.play_queue_select_all_checkbox)
        self.play_queue_selection_count = QLabel("0 items selected")
        self.play_queue_selection_count.setObjectName("muted")
        selection_layout.addWidget(self.play_queue_selection_count)
        self.play_queue_clear_selection_button = QPushButton("Clear selection")
        self.play_queue_clear_selection_button.setObjectName(
            "selectionClearButton"
        )
        self.play_queue_clear_selection_button.clicked.connect(
            self.clear_play_queue_selection
        )
        selection_layout.addWidget(self.play_queue_clear_selection_button)
        selection_layout.addStretch(1)
        self.play_queue_remove_selected_button = QPushButton("Remove selected")
        self.play_queue_remove_selected_button.clicked.connect(
            self.remove_selected_play_queue_items
        )
        selection_layout.addWidget(self.play_queue_remove_selected_button)
        self.play_queue_selection_toolbar.hide()
        layout.addWidget(self.play_queue_selection_toolbar)

        self.play_queue_empty_state = QFrame()
        self.play_queue_empty_state.setObjectName("queueEmptyState")
        self.play_queue_empty_state.setMinimumHeight(280)
        empty_layout = QVBoxLayout(self.play_queue_empty_state)
        empty_layout.setContentsMargins(24, 28, 24, 28)
        empty_layout.setSpacing(12)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_icon = QLabel()
        empty_icon.setPixmap(
            self.style().standardIcon(
                QStyle.StandardPixmap.SP_MediaPlay
            ).pixmap(44, 44)
        )
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        empty_heading = QLabel("Your queue is empty")
        empty_heading.setObjectName("queueEmptyHeading")
        empty_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_heading, 0, Qt.AlignmentFlag.AlignCenter)
        empty_description = QLabel(
            "Add something to play next from Home, your libraries, or Downloads."
        )
        empty_description.setObjectName("queueEmptyDescription")
        empty_description.setWordWrap(True)
        empty_description.setMaximumWidth(560)
        empty_description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(
            empty_description,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        empty_actions = QHBoxLayout()
        empty_actions.setSpacing(8)
        browse_library = QPushButton("Browse Video Library")
        browse_library.setObjectName("primaryButton")
        browse_library.clicked.connect(self.show_video_library)
        empty_actions.addWidget(browse_library)
        open_downloaded = QPushButton("Open Downloads")
        open_downloaded.setObjectName("queueOpenDownloadsButton")
        open_downloaded.clicked.connect(self.show_downloaded)
        empty_actions.addWidget(open_downloaded)
        empty_layout.addLayout(empty_actions)
        layout.addWidget(self.play_queue_empty_state, 1)

        self.play_queue_list = QListWidget()
        self.play_queue_list.setObjectName("playQueueList")
        self.play_queue_list.setFrameShape(QFrame.Shape.NoFrame)
        self.play_queue_list.setAlternatingRowColors(True)
        self.play_queue_list.setSpacing(3)
        self.play_queue_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        self.play_queue_list.itemDoubleClicked.connect(self.play_queue_item_from_row)
        self.play_queue_list.hide()
        layout.addWidget(self.play_queue_list, 1)
        self.refresh_play_queue()
        return page

    def build_history_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 22, 24, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel("Recent Activity")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        heading.addWidget(title)
        subtitle = QLabel(
            "Recently played and downloaded media from this device."
        )
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        self.history_count_label = QLabel("0 items")
        self.history_count_label.setObjectName("muted")
        header.addWidget(self.history_count_label)
        self.history_clear_button = QPushButton("Clear history")
        self.history_clear_button.clicked.connect(self.clear_history)
        header.addWidget(self.history_clear_button)
        layout.addLayout(header)

        self.history_status_label = QLabel(self.history_load_warning)
        self.history_status_label.setObjectName("muted")
        self.history_status_label.setWordWrap(True)
        layout.addWidget(self.history_status_label)
        self.history_empty_label = QLabel("No recent activity yet.")
        self.history_empty_label.setObjectName("muted")
        self.history_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_empty_label.setMinimumHeight(140)
        layout.addWidget(self.history_empty_label)
        self.history_list = QListWidget()
        self.history_list.setAlternatingRowColors(True)
        self.history_list.setSpacing(4)
        self.history_list.hide()
        layout.addWidget(self.history_list, 1)
        self.refresh_history()
        return page

    def refresh_history(self):
        if not hasattr(self, "history_list"):
            return
        self.history_list.clear()
        kind_labels = {
            "played": "Played",
            "download": "Downloaded",
            "download-ready": "Queued for download",
        }
        for entry in reversed(self.history[-20:]):
            title = str(entry.get("title") or "Untitled media")
            timestamp = str(entry.get("time") or "")
            kind = kind_labels.get(str(entry.get("kind") or ""), "Activity")
            item = QListWidgetItem(
                f"{title}\n{timestamp} · {kind}"
            )
            item.setToolTip(title)
            item.setSizeHint(QSize(100, 58))
            self.history_list.addItem(item)
        count = len(self.history)
        self.history_count_label.setText(
            f"{count} item" if count == 1 else f"{count} items"
        )
        has_history = bool(self.history)
        self.history_list.setVisible(has_history)
        self.history_empty_label.setVisible(not has_history)
        self.history_clear_button.setEnabled(has_history)
        if self.history_load_warning:
            self.history_status_label.setText(self.history_load_warning)

    def persist_history(self):
        try:
            services.save_json(services.HISTORY_FILE, self.history[-200:])
        except (OSError, TypeError, ValueError) as error:
            self.history_status_label.setText(
                f"Couldn't save recent activity: {error}"
            )
            return False
        self.history_load_warning = ""
        self.history_status_label.clear()
        return True

    def add_history(self, title, kind="played"):
        if not self.remember_recent_media:
            return False
        entry = {
            "title": str(title or "Untitled media"),
            "kind": str(kind),
            "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        previous_history = self.history
        self.history = [*self.history, entry][-200:]
        if not self.persist_history():
            self.history = previous_history
            self.refresh_history()
            return False
        self.refresh_history()
        return True

    def clear_history(self):
        if not self.history:
            return False
        answer = QMessageBox.question(
            self,
            "Clear recent activity",
            "Remove all saved playback and download activity?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        previous_history = self.history
        self.history = []
        if not self.persist_history():
            self.history = previous_history
            self.refresh_history()
            return False
        self.refresh_history()
        self.show_confirmation_toast("Recent activity cleared.")
        return True

    def build_playlists_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 22, 24, 18)
        layout.setSpacing(12)
        self.playlist_content_stack = QStackedWidget()

        list_page = QWidget()
        list_layout = QVBoxLayout(list_page)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(12)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel("Playlists")
        title.setStyleSheet("font-size: 30px; font-weight: 700;")
        heading.addWidget(title)
        subtitle = QLabel("Keep your favorite online and local media together.")
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        self.playlist_create_button = QPushButton("New playlist")
        self.playlist_create_button.setObjectName("primaryButton")
        self.playlist_create_button.clicked.connect(
            lambda _checked=False: self.create_playlist()
        )
        header.addWidget(self.playlist_create_button)
        header.addStretch(1)
        sort_label = QLabel("Sort by:")
        sort_label.setObjectName("muted")
        header.addWidget(sort_label)
        self.playlist_sort_combo = QComboBox()
        self.playlist_sort_combo.addItems(
            ["Recently added", "A–Z", "Z–A"]
        )
        self.playlist_sort_combo.setFixedWidth(150)
        self.playlist_sort_combo.currentTextChanged.connect(
            self.refresh_playlists
        )
        header.addWidget(self.playlist_sort_combo)
        list_layout.addLayout(header)

        self.playlist_status_label = QLabel("")
        self.playlist_status_label.setObjectName("muted")
        self.playlist_status_label.setWordWrap(True)
        list_layout.addWidget(self.playlist_status_label)

        self.playlist_empty_label = QLabel(
            "No playlists yet.\nCreate a playlist, then save media from Home or add local audio."
        )
        self.playlist_empty_label.setObjectName("muted")
        self.playlist_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.playlist_empty_label.setMinimumHeight(140)
        list_layout.addWidget(self.playlist_empty_label)
        self.playlist_list = QListWidget()
        self.playlist_list.setObjectName("playlistGrid")
        self.playlist_list.setFrameShape(QFrame.Shape.NoFrame)
        self.playlist_list.setViewMode(QListView.ViewMode.IconMode)
        self.playlist_list.setFlow(QListView.Flow.LeftToRight)
        self.playlist_list.setWrapping(True)
        self.playlist_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.playlist_list.setMovement(QListView.Movement.Static)
        self.playlist_list.setSelectionMode(
            QListWidget.SelectionMode.SingleSelection
        )
        self.playlist_list.setSpacing(8)
        self.playlist_list.setGridSize(QSize(194, 188))
        self.playlist_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        self.playlist_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.playlist_list.itemClicked.connect(
            self.open_playlist_from_item
        )
        self.playlist_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.playlist_list.customContextMenuRequested.connect(
            lambda position, widget=self.playlist_list:
            self.show_playlist_context_menu(widget, position)
        )
        self.playlist_list.hide()
        list_layout.addWidget(self.playlist_list, 1)
        self.playlist_content_stack.addWidget(list_page)

        detail_page = QWidget()
        detail_layout = QVBoxLayout(detail_page)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(12)
        playlist_hero = QFrame()
        playlist_hero.setObjectName("surfacePanel")
        detail_header = QHBoxLayout(playlist_hero)
        detail_header.setContentsMargins(18, 18, 18, 18)
        detail_header.setSpacing(22)
        self.playlist_detail_cover = QLabel()
        detail_cover_size = self.playlist_detail_cover_size()
        self.playlist_detail_cover.setFixedSize(
            detail_cover_size,
            detail_cover_size,
        )
        self.playlist_detail_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail_header.addWidget(self.playlist_detail_cover)
        detail_heading = QVBoxLayout()
        self.playlist_detail_title = QLabel("")
        self.playlist_detail_title.setStyleSheet(
            "font-size: 32px; font-weight: 800; "
            "background: transparent;"
        )
        detail_heading.addWidget(self.playlist_detail_title)
        self.playlist_detail_count = QLabel("0 items")
        self.playlist_detail_count.setObjectName("muted")
        detail_heading.addWidget(self.playlist_detail_count)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.playlist_play_all_button = QPushButton("Play all")
        self.playlist_play_all_button.setObjectName("primaryButton")
        self.playlist_play_all_button.clicked.connect(
            lambda: self.play_playlist(self.current_playlist_name)
        )
        actions.addWidget(self.playlist_play_all_button)
        self.playlist_add_audio_button = QPushButton("Add audio")
        self.playlist_add_audio_button.setObjectName("playlistHeaderAction")
        self.playlist_add_audio_button.setToolTip(
            "Add local audio files to this playlist"
        )
        self.playlist_add_audio_button.clicked.connect(
            self.add_local_audio_to_playlist
        )
        actions.addWidget(self.playlist_add_audio_button)
        self.playlist_rename_button = QPushButton("Rename")
        self.playlist_rename_button.setObjectName("playlistHeaderAction")
        self.playlist_rename_button.clicked.connect(
            lambda: self.rename_playlist(self.current_playlist_name)
        )
        actions.addWidget(self.playlist_rename_button)
        self.playlist_delete_button = QPushButton("Delete")
        self.playlist_delete_button.setObjectName("playlistHeaderAction")
        self.playlist_delete_button.clicked.connect(
            lambda: self.delete_playlist(self.current_playlist_name)
        )
        actions.addWidget(self.playlist_delete_button)
        for button in (
            self.playlist_play_all_button,
            self.playlist_add_audio_button,
            self.playlist_rename_button,
            self.playlist_delete_button,
        ):
            button.setSizePolicy(
                QSizePolicy.Policy.Fixed,
                QSizePolicy.Policy.Fixed,
            )
            button.setMinimumHeight(38)
        actions.addStretch(1)
        detail_heading.addSpacing(8)
        detail_heading.addLayout(actions)
        detail_header.addLayout(detail_heading, 1)
        detail_layout.addWidget(playlist_hero)

        self.playlist_selection_toolbar = QWidget()
        self.playlist_selection_toolbar.setObjectName(
            "playlistSelectionToolbar"
        )
        selection_layout = QHBoxLayout(self.playlist_selection_toolbar)
        selection_layout.setContentsMargins(8, 4, 8, 4)
        self.playlist_select_all_checkbox = SelectionCheckBox()
        self.playlist_select_all_checkbox.setObjectName(
            "playlistSelectAllCheckbox"
        )
        self.playlist_select_all_checkbox.setAccessibleName(
            "Select all playlist items"
        )
        self.playlist_select_all_checkbox.setToolTip(
            "Select all playlist items"
        )
        self.playlist_select_all_checkbox.toggled.connect(
            self.select_all_playlist_items
        )
        selection_layout.addWidget(self.playlist_select_all_checkbox)
        self.playlist_selection_count = QLabel("0 selected")
        self.playlist_selection_count.setObjectName("muted")
        selection_layout.addWidget(self.playlist_selection_count)
        playlist_separator = QLabel("•")
        playlist_separator.setObjectName("muted")
        selection_layout.addWidget(playlist_separator)
        self.playlist_clear_selection_button = QPushButton("Clear")
        self.playlist_clear_selection_button.setObjectName(
            "selectionClearButton"
        )
        self.playlist_clear_selection_button.clicked.connect(
            self.clear_playlist_selection
        )
        selection_layout.addWidget(self.playlist_clear_selection_button)
        selection_layout.addStretch(1)
        self.playlist_play_selected_button = QPushButton("▶  Play")
        self.playlist_play_selected_button.clicked.connect(
            self.play_selected_playlist_items
        )
        selection_layout.addWidget(self.playlist_play_selected_button)
        self.playlist_queue_selected_button = QPushButton("Play next")
        self.playlist_queue_selected_button.clicked.connect(
            self.queue_selected_playlist_items
        )
        selection_layout.addWidget(self.playlist_queue_selected_button)
        self.playlist_add_to_button = QPushButton("Add to")
        self.playlist_add_to_button.clicked.connect(
            self.add_selected_playlist_items_to_playlist
        )
        selection_layout.addWidget(self.playlist_add_to_button)
        self.playlist_move_up_button = QPushButton("Move up")
        self.playlist_move_up_button.clicked.connect(
            lambda: self.move_selected_playlist_items(-1)
        )
        selection_layout.addWidget(self.playlist_move_up_button)
        self.playlist_move_down_button = QPushButton("Move down")
        self.playlist_move_down_button.clicked.connect(
            lambda: self.move_selected_playlist_items(1)
        )
        selection_layout.addWidget(self.playlist_move_down_button)
        self.playlist_remove_selected_button = QPushButton("Remove")
        self.playlist_remove_selected_button.clicked.connect(
            self.remove_selected_playlist_items
        )
        selection_layout.addWidget(self.playlist_remove_selected_button)
        self.playlist_selection_toolbar.hide()
        detail_layout.addWidget(self.playlist_selection_toolbar)

        self.playlist_detail_status = QLabel("")
        self.playlist_detail_status.setObjectName("muted")
        self.playlist_detail_status.setWordWrap(True)
        detail_layout.addWidget(self.playlist_detail_status)
        self.playlist_detail_empty_label = QLabel(
            "This playlist is empty. Save media from Home or add local audio."
        )
        self.playlist_detail_empty_label.setObjectName("muted")
        self.playlist_detail_empty_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.playlist_detail_empty_label.setMinimumHeight(120)
        detail_layout.addWidget(self.playlist_detail_empty_label)
        self.playlist_track_list = PlaylistTrackList()
        self.playlist_track_list.setObjectName("playlistTrackList")
        self.playlist_track_list.setFrameShape(QFrame.Shape.NoFrame)
        self.playlist_track_list.setAlternatingRowColors(True)
        self.playlist_track_list.setSpacing(2)
        self.playlist_track_list.setDragDropMode(
            QAbstractItemView.DragDropMode.InternalMove
        )
        self.playlist_track_list.setDefaultDropAction(
            Qt.DropAction.MoveAction
        )
        self.playlist_track_list.setDragDropOverwriteMode(False)
        self.playlist_track_list.setDropIndicatorShown(True)
        self.playlist_track_list.setToolTip(
            "Drag tracks to change their order."
        )
        self.playlist_track_list.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection
        )
        self.playlist_track_list.items_reordered.connect(
            self.persist_playlist_track_order
        )
        self.playlist_track_list.itemSelectionChanged.connect(
            self.update_playlist_selection_toolbar
        )
        self.playlist_track_list.itemChanged.connect(
            self.update_playlist_selection_toolbar
        )
        self.playlist_track_list.itemDoubleClicked.connect(
            self.play_playlist_item_from_row
        )
        self.playlist_track_list.hide()
        detail_layout.addWidget(self.playlist_track_list, 1)
        self.playlist_content_stack.addWidget(detail_page)

        layout.addWidget(self.playlist_content_stack, 1)
        self.refresh_playlists()
        return page

    def build_settings_row(
        self,
        title,
        icon_kind,
        description="",
        control=None,
    ):
        row = QFrame()
        row.setObjectName("settingsRow")
        row.setMinimumHeight(66 if description else 58)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(16, 10, 14, 10)
        row_layout.setSpacing(14)

        icon = QLabel()
        icon.setObjectName("settingsIcon")
        icon.setProperty("settingsIconKind", icon_kind)
        icon.setFixedSize(24, 24)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(
            create_settings_icon(
                icon_kind,
                24,
                self.theme_colors()["secondary_text"],
            )
        )
        row_layout.addWidget(icon)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(3)
        title_label = QLabel(title)
        title_label.setObjectName("settingsRowTitle")
        text_layout.addWidget(title_label)
        if description:
            description_label = (
                description
                if isinstance(description, QLabel)
                else QLabel(description)
            )
            description_label.setObjectName("settingsRowDescription")
            description_label.setWordWrap(True)
            text_layout.addWidget(description_label)
        row_layout.addLayout(text_layout, 1)
        if control is not None:
            row_layout.addWidget(
                control,
                0,
                Qt.AlignmentFlag.AlignVCenter,
            )
        return row

    def open_open_source_licenses(self):
        notice_paths = (
            services.BASE_DIR / "THIRD-PARTY-NOTICES.txt",
            services.BASE_DIR / "packaging" / "THIRD_PARTY_NOTICES.txt",
        )
        notice_path = next(
            (path for path in notice_paths if path.is_file()),
            None,
        )
        if notice_path is None:
            QMessageBox.warning(
                self,
                "Open Source Licenses",
                "The third-party notices file could not be found.",
            )
            return
        if not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(notice_path))
        ):
            QMessageBox.warning(
                self,
                "Open Source Licenses",
                "The third-party notices file could not be opened.",
            )

    def toggle_settings_folder_panel(self, media_type, expanded):
        panel = self.settings_folder_panels[media_type]
        button = self.settings_folder_expand_buttons[media_type]
        panel.setVisible(expanded)
        button.setArrowType(
            Qt.ArrowType.DownArrow
            if expanded
            else Qt.ArrowType.RightArrow
        )
        action = "Hide" if expanded else "Show"
        button.setAccessibleName(
            f"{action} {media_type} library locations"
        )
        button.setToolTip(
            f"{action} {media_type} library locations"
        )

    def build_settings_page(self):
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(28, 22, 28, 22)
        page_layout.setSpacing(0)

        settings_content = QWidget()
        settings_content.setObjectName("settingsContent")
        settings_content.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Expanding,
        )
        settings_content_layout = QVBoxLayout(settings_content)
        settings_content_layout.setContentsMargins(0, 0, 0, 0)
        settings_content_layout.setSpacing(12)
        page_layout.addWidget(settings_content, 1)

        title = QLabel("Settings")
        title.setStyleSheet("font-size: 36px; font-weight: 700;")
        settings_content_layout.addWidget(title)

        autosave_note = QLabel("Changes are saved automatically.")
        autosave_note.setObjectName("settingsAutoSaveNote")
        autosave_note.setStyleSheet(
            "background: transparent; font-size: 13px;"
        )
        self.settings_autosave_note = autosave_note
        settings_content_layout.addWidget(autosave_note)

        self.settings_status_label = QLabel(self.settings_load_warning)
        self.settings_status_label.setObjectName("settingsStatus")
        self.settings_status_label.setWordWrap(True)
        if not self.settings_load_warning:
            self.settings_status_label.hide()
        settings_content_layout.addWidget(self.settings_status_label)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(0)

        self.settings_folder_panels = {}
        self.settings_folder_expand_buttons = {}

        libraries_heading = QLabel("Libraries")
        libraries_heading.setObjectName("settingsSectionHeading")
        layout.addSpacing(8)
        layout.addWidget(libraries_heading)
        layout.addSpacing(8)

        for media_type, title_text in (
            ("music", "Music library locations"),
            ("video", "Video library locations"),
        ):
            controls = QWidget()
            controls.setObjectName("settingsRowControls")
            controls_layout = QHBoxLayout(controls)
            controls_layout.setContentsMargins(0, 0, 0, 0)
            controls_layout.setSpacing(8)

            add_folder_button = QPushButton("Add folder")
            add_folder_button.setObjectName("settingsAddFolderButton")
            add_folder_button.setIcon(
                QIcon(
                    create_settings_icon(
                        "folder",
                        18,
                        self.theme_colors()["secondary_text"],
                    )
                )
            )
            add_folder_button.setIconSize(QSize(18, 18))
            add_folder_button.clicked.connect(
                lambda _checked=False, kind=media_type:
                self.add_library_folder(kind)
            )
            controls_layout.addWidget(add_folder_button)

            expand_button = QToolButton()
            expand_button.setObjectName("settingsExpandButton")
            expand_button.setArrowType(Qt.ArrowType.RightArrow)
            expand_button.setCheckable(True)
            expand_button.setAccessibleName(
                f"Show {media_type} library locations"
            )
            expand_button.setToolTip(
                f"Show {media_type} library locations"
            )
            expand_button.toggled.connect(
                lambda expanded, kind=media_type:
                self.toggle_settings_folder_panel(kind, expanded)
            )
            controls_layout.addWidget(expand_button)

            layout.addWidget(
                self.build_settings_row(
                    title_text,
                    "folder",
                    control=controls,
                )
            )
            layout.addSpacing(4)

            folder_panel = QWidget()
            folder_panel.setObjectName("settingsLibraryFolderPanel")
            folder_panel_layout = QVBoxLayout(folder_panel)
            folder_panel_layout.setContentsMargins(42, 0, 0, 4)
            folder_panel_layout.setSpacing(5)
            setattr(
                self,
                f"{media_type}_library_folder_list_layout",
                folder_panel_layout,
            )
            self.settings_folder_panels[media_type] = folder_panel
            self.settings_folder_expand_buttons[media_type] = expand_button
            self.refresh_library_folder_list(media_type)
            folder_panel.hide()
            layout.addWidget(folder_panel)
            layout.addSpacing(8)

        refresh_button = QPushButton("Refresh")
        refresh_button.setToolTip(
            "Rescan your configured video and music library folders."
        )
        refresh_button.clicked.connect(self.refresh_all_libraries)
        layout.addWidget(
            self.build_settings_row(
                "Refresh libraries",
                "refresh",
                control=refresh_button,
            )
        )

        personalization_heading = QLabel("Personalization")
        personalization_heading.setObjectName("settingsSectionHeading")
        layout.addSpacing(24)
        layout.addWidget(personalization_heading)
        layout.addSpacing(8)

        self.settings_theme_combo = QComboBox()
        self.settings_theme_combo.addItems(
            ["Use system setting", "Light", "Dark"]
        )
        self.settings_theme_combo.setFixedWidth(190)
        self.settings_theme_combo.setCurrentText(
            "Use system setting"
            if self.appearance_mode_preference == "System"
            else self.appearance_mode_preference
        )
        self.settings_theme_combo.currentTextChanged.connect(
            self.change_appearance_mode
        )
        layout.addWidget(
            self.build_settings_row(
                "App theme",
                "theme",
                "Choose a light or dark appearance, or follow the system setting.",
                self.settings_theme_combo,
            )
        )
        layout.addSpacing(4)

        self.settings_accent_combo = QComboBox()
        self.settings_accent_combo.addItems(list(services.ACCENT_PALETTES))
        self.settings_accent_combo.setFixedWidth(190)
        self.settings_accent_combo.setCurrentText(self.accent_color_preference)
        self.settings_accent_combo.currentTextChanged.connect(
            self.change_accent_color
        )
        layout.addWidget(
            self.build_settings_row(
                "Accent color",
                "palette",
                "Used for selection, playback controls, and progress indicators.",
                self.settings_accent_combo,
            )
        )
        layout.addSpacing(4)

        self.remember_recent_media_checkbox = QCheckBox()
        self.remember_recent_media_checkbox.setAccessibleName(
            "Remember recent media"
        )
        self.remember_recent_media_checkbox.setToolTip(
            "Save playback and download activity."
        )
        self.remember_recent_media_checkbox.setChecked(
            self.remember_recent_media
        )
        self.remember_recent_media_checkbox.toggled.connect(
            self.change_remember_recent_media
        )
        layout.addWidget(
            self.build_settings_row(
                "Remember recent media",
                "history",
                "Save activity and restore the last local music queue without "
                "starting playback automatically.",
                self.remember_recent_media_checkbox,
            )
        )
        layout.addSpacing(4)

        self.online_art_lookup_checkbox = QCheckBox()
        self.online_art_lookup_checkbox.setAccessibleName(
            "Look up missing album artwork online"
        )
        self.online_art_lookup_checkbox.setToolTip(
            "Search Apple’s iTunes catalog when local artwork is missing."
        )
        self.online_art_lookup_checkbox.setChecked(
            self.lookup_missing_music_art_online
        )
        self.online_art_lookup_checkbox.toggled.connect(
            self.change_online_art_lookup
        )
        layout.addWidget(
            self.build_settings_row(
                "Online album artwork",
                "artwork",
                "Look up missing artwork in Apple’s iTunes catalog using the "
                "track title and artist.",
                self.online_art_lookup_checkbox,
            )
        )

        downloads_heading = QLabel("Downloads")
        downloads_heading.setObjectName("settingsSectionHeading")
        layout.addSpacing(24)
        layout.addWidget(downloads_heading)
        layout.addSpacing(8)

        self.settings_download_folder_label = QLabel(
            str(self.download_folder)
        )
        self.settings_download_folder_label.setObjectName(
            "settingsRowDescription"
        )
        self.settings_download_folder_label.setWordWrap(True)
        self.settings_download_folder_label.setToolTip(str(self.download_folder))
        download_controls = QWidget()
        download_controls.setObjectName("settingsRowControls")
        download_controls_layout = QHBoxLayout(download_controls)
        download_controls_layout.setContentsMargins(0, 0, 0, 0)
        download_controls_layout.setSpacing(8)
        choose_folder_button = QPushButton("Choose folder")
        choose_folder_button.clicked.connect(self.choose_download_folder)
        download_controls_layout.addWidget(choose_folder_button)
        reset_folder_button = QPushButton("Reset")
        reset_folder_button.setToolTip(
            "Use the standard KielPlay Videos folder"
        )
        reset_folder_button.clicked.connect(self.reset_download_folder)
        download_controls_layout.addWidget(reset_folder_button)
        layout.addWidget(
            self.build_settings_row(
                "Default save folder",
                "download",
                self.settings_download_folder_label,
                control=download_controls,
            )
        )

        about_heading = QLabel("About")
        about_heading.setObjectName("settingsSectionHeading")
        layout.addSpacing(24)
        layout.addWidget(about_heading)
        layout.addSpacing(8)
        layout.addWidget(
            self.build_settings_row(
                "KielPlay",
                "about",
                f"Version {services.APP_VERSION}",
            )
        )
        open_licenses_button = QPushButton("Open Source Licenses")
        open_licenses_button.setObjectName("openSourceLicensesButton")
        open_licenses_button.setAccessibleName("Open Source Licenses")
        open_licenses_button.setToolTip(
            "View third-party software notices and license information"
        )
        open_licenses_button.clicked.connect(
            self.open_open_source_licenses
        )
        layout.addWidget(
            self.build_settings_row(
                "Open Source Licenses",
                "about",
                "View third-party software notices and license information.",
                control=open_licenses_button,
            )
        )
        layout.addSpacing(20)

        scroll_area.setWidget(content)
        settings_content_layout.addWidget(scroll_area, 1)
        return page

    def build_sidebar(self):
        sidebar = QFrame()
        sidebar.setFixedWidth(280)
        sidebar.setObjectName("sidebar")
        self.sidebar = sidebar
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(6)
        navigation_scroll = QScrollArea()
        navigation_scroll.setObjectName("sidebarNavigationScroll")
        navigation_scroll.setFrameShape(QFrame.Shape.NoFrame)
        navigation_scroll.setWidgetResizable(True)
        navigation_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        navigation_scroll.setStyleSheet(
            "QScrollArea#sidebarNavigationScroll { "
            "background: transparent; border: 0; }"
        )
        navigation_scroll.viewport().setStyleSheet(
            "background: transparent;"
        )
        navigation_content = QWidget()
        navigation_content.setStyleSheet("background: transparent;")
        navigation_layout = QVBoxLayout(navigation_content)
        navigation_layout.setContentsMargins(0, 0, 0, 0)
        navigation_layout.setSpacing(6)
        navigation_scroll.setWidget(navigation_content)
        self.sidebar_navigation_scroll = navigation_scroll
        layout.addWidget(navigation_scroll, 1)

        navigation = {
            "Home": self.show_home_feed,
            "Video Library": self.show_video_library,
            "Music Library": self.show_music_library,
            "Play Queue": self.show_play_queue,
            "Downloader": self.show_downloader,
            "Downloaded": self.show_downloaded,
            "Playlists": self.show_playlists,
            "Settings": self.show_settings,
        }
        self.sidebar_buttons = {}
        settings_button = None
        shortcut_index = 0
        for name in (
            "Home",
            "Video Library",
            "Music Library",
            "Play Queue",
            "Downloader",
            "Downloaded",
            "Playlists",
            "Settings",
        ):
            button = QPushButton(name, sidebar)
            button.setCheckable(True)
            button.setChecked(
                name == ("Home" if HOME_FEED_ENABLED else "Video Library")
            )
            button.setObjectName("sidebarNavigationButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if name == "Music Library":
                button.setText(f"♫   {name}")
            else:
                button.setText(name)
                button.setIcon(self.create_sidebar_navigation_icon(name))
                button.setIconSize(
                    QSize(24, 24) if name == "Settings" else QSize(18, 18)
                )
                if name == "Settings":
                    button.setProperty("navigationemphasis", True)
            button.setAccessibleName(name)
            self.sidebar_buttons[name] = button
            button.clicked.connect(
                self.toggle_playlists_page
                if name == "Playlists"
                else navigation[name]
            )
            if name == "Home" and not HOME_FEED_ENABLED:
                button.setToolTip("The Home feed is under construction")
                button.hide()
                continue
            shortcut_index += 1
            button.setToolTip(f"{name}  ·  Ctrl+{shortcut_index}")
            if name == "Settings":
                settings_button = button
                continue
            if name == "Playlists":
                playlist_nav = QWidget()
                playlist_nav_layout = QHBoxLayout(playlist_nav)
                playlist_nav_layout.setContentsMargins(0, 0, 0, 0)
                playlist_nav_layout.setSpacing(2)
                playlist_nav_layout.addWidget(button, 1)

                self.playlist_sidebar_expand_button = QToolButton()
                self.playlist_sidebar_expand_button.setObjectName(
                    "playlistSidebarExpandButton"
                )
                self.playlist_sidebar_expand_button.setCursor(
                    Qt.CursorShape.PointingHandCursor
                )
                self.playlist_sidebar_expand_button.setArrowType(
                    Qt.ArrowType.RightArrow
                )
                self.playlist_sidebar_expand_button.setAccessibleName(
                    "Expand playlists"
                )
                self.playlist_sidebar_expand_button.setToolTip(
                    "Show playlists in navigation"
                )
                self.playlist_sidebar_expand_button.clicked.connect(
                    self.toggle_playlist_sidebar
                )
                playlist_nav_layout.addWidget(
                    self.playlist_sidebar_expand_button
                )
                navigation_layout.addWidget(playlist_nav)

                self.playlist_sidebar_list = QListWidget()
                self.playlist_sidebar_list.setObjectName(
                    "playlistSidebarList"
                )
                self.playlist_sidebar_list.setCursor(
                    Qt.CursorShape.PointingHandCursor
                )
                self.playlist_sidebar_list.setIconSize(QSize(20, 20))
                self.playlist_sidebar_list.setFrameShape(
                    QFrame.Shape.NoFrame
                )
                self.playlist_sidebar_list.setMaximumHeight(210)
                self.playlist_sidebar_list.setHorizontalScrollBarPolicy(
                    Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                )
                self.playlist_sidebar_list.itemClicked.connect(
                    self.open_playlist_from_sidebar
                )
                self.playlist_sidebar_list.setContextMenuPolicy(
                    Qt.ContextMenuPolicy.CustomContextMenu
                )
                self.playlist_sidebar_list.customContextMenuRequested.connect(
                    lambda position, widget=self.playlist_sidebar_list:
                    self.show_playlist_context_menu(widget, position)
                )
                self.playlist_sidebar_list.hide()
                navigation_layout.addWidget(self.playlist_sidebar_list)
                self.playlist_sidebar_expanded = False
            else:
                navigation_layout.addWidget(button)
        navigation_layout.addStretch(1)
        if settings_button is not None:
            layout.addWidget(settings_button)
        return sidebar

    def toggle_playlist_sidebar(self):
        self.playlist_sidebar_expanded = not self.playlist_sidebar_expanded
        self.playlist_sidebar_list.setVisible(
            self.playlist_sidebar_expanded
        )
        self.playlist_sidebar_expand_button.setArrowType(
            Qt.ArrowType.DownArrow
            if self.playlist_sidebar_expanded
            else Qt.ArrowType.RightArrow
        )
        label = "Collapse" if self.playlist_sidebar_expanded else "Expand"
        self.playlist_sidebar_expand_button.setAccessibleName(
            f"{label} playlists"
        )
        self.playlist_sidebar_expand_button.setToolTip(
            f"{label} playlists in navigation"
        )

    def refresh_playlist_sidebar(self):
        playlist_sidebar = getattr(self, "playlist_sidebar_list", None)
        if playlist_sidebar is None:
            return
        playlist_detail = getattr(self, "playlist_content_stack", None)
        selected_name = (
            self.current_playlist_name
            if playlist_detail is not None
            and playlist_detail.currentIndex() == 1
            else None
        )
        playlist_sidebar.clear()
        for name in sorted(self.playlists, key=str.casefold):
            item = QListWidgetItem(name)
            item.setIcon(
                QIcon(
                    create_playlist_entry_icon(
                        20,
                        self.theme_colors()["text"],
                    )
                )
            )
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            playlist_sidebar.addItem(item)
            if name == selected_name:
                playlist_sidebar.setCurrentItem(item)

    def open_playlist_from_sidebar(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(name, str):
            return
        self.show_playlists()
        self.open_playlist_detail(name)

    def show_playlist_context_menu(self, list_widget, position):
        item = list_widget.itemAt(position)
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(name, str) or name not in self.playlists:
            return
        menu = QMenu(self)
        open_action = menu.addAction("Open")
        rename_action = menu.addAction("Rename")
        delete_action = menu.addAction("Delete")
        selected_action = menu.exec(
            list_widget.viewport().mapToGlobal(position)
        )
        if selected_action == open_action:
            self.show_playlists()
            self.open_playlist_detail(name)
        elif selected_action == rename_action:
            self.rename_playlist(name)
        elif selected_action == delete_action:
            self.delete_playlist(name)

    def build_app_toolbar(self):
        toolbar = QFrame()
        toolbar.setObjectName("appToolbar")
        toolbar.setFixedHeight(58)
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(18, 0, 22, 0)
        layout.setSpacing(12)

        self.sidebar_toggle_button = QPushButton()
        self.sidebar_toggle_button.setObjectName("sidebarToggleButton")
        self.sidebar_toggle_button.setFixedSize(40, 40)
        self.sidebar_toggle_button.setIconSize(QSize(22, 22))
        self.sidebar_toggle_button.setCheckable(True)
        self.sidebar_toggle_button.clicked.connect(self.toggle_sidebar)
        layout.addWidget(self.sidebar_toggle_button)

        layout.addStretch(1)
        self.update_sidebar_toggle_button()
        return toolbar

    def set_active_page_label(self, name):
        self.current_page_name = name

    def create_sidebar_navigation_icon(self, name):
        colors = self.theme_colors()
        icon_kinds = {
            "Play Queue": "queue",
            "Downloader": "downloader",
            "Downloaded": "downloaded",
            "Playlists": "playlists",
            "Settings": "settings",
        }
        size = 24 if name == "Settings" else 18
        if name == "Home":
            make_icon = create_home_icon
        elif name == "Video Library":
            make_icon = create_video_library_icon
        else:
            make_icon = lambda icon_size, color: create_navigation_icon(
                icon_kinds[name],
                icon_size,
                color,
            )

        icon = QIcon()
        icon.addPixmap(
            make_icon(size, colors["secondary_text"]),
            QIcon.Mode.Normal,
            QIcon.State.Off,
        )
        icon.addPixmap(
            make_icon(size, colors["accent"]),
            QIcon.Mode.Normal,
            QIcon.State.On,
        )
        return icon

    def update_sidebar_toggle_button(self):
        if not hasattr(self, "sidebar_toggle_button"):
            return
        self.sidebar_toggle_button.setChecked(self.sidebar_visible)
        color = self.theme_colors()[
            "accent" if self.sidebar_visible else "secondary_text"
        ]
        icon = QPixmap(28, 28)
        icon.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(3, 4, 22, 20, 4, 4)
        painter.drawLine(10, 5, 10, 23)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(5, 7, 3, 14, 1, 1)
        painter.end()
        self.sidebar_toggle_button.setIcon(QIcon(icon))
        action = "Hide" if self.sidebar_visible else "Show"
        self.sidebar_toggle_button.setAccessibleName(f"{action} navigation")
        self.sidebar_toggle_button.setToolTip(
            f"{action} navigation  ·  Ctrl+B"
        )

    def toggle_sidebar(self):
        self.sidebar_visible = not self.sidebar_visible
        self.settings["sidebar_visible"] = self.sidebar_visible
        if not self.immersive_player_active:
            self.sidebar.setVisible(self.sidebar_visible)
        self.update_sidebar_toggle_button()
        self.persist_settings()

    def bind_navigation_shortcuts(self):
        self.sidebar_toggle_shortcut = QShortcut(
            QKeySequence("Ctrl+B"),
            self,
        )
        self.sidebar_toggle_shortcut.activated.connect(self.toggle_sidebar)
        self.navigation_shortcuts = []
        shortcut_index = 0
        for button in self.sidebar_buttons.values():
            if button.isHidden():
                continue
            shortcut_index += 1
            shortcut = QShortcut(
                QKeySequence(f"Ctrl+{shortcut_index}"),
                self,
            )
            shortcut.activated.connect(button.click)
            self.navigation_shortcuts.append(shortcut)
        self.history_shortcut = QShortcut(QKeySequence("Ctrl+9"), self)
        self.history_shortcut.activated.connect(self.show_history)
        self.navigation_shortcuts.append(self.history_shortcut)

    def update_grid_size(self):
        width = max(1, self.view.viewport().width())
        columns = max(1, min(6, width // HOME_MIN_CARD_WIDTH))
        cell_width = max(HOME_MIN_CARD_WIDTH, width // columns - 8)
        self.view.setGridSize(QSize(cell_width, HOME_CARD_HEIGHT))

    def select_category(self, category):
        if not HOME_FEED_ENABLED:
            self.show_home_feed()
            return
        for name, button in self.category_buttons.items():
            button.setChecked(name == category)
        self.sidebar_buttons["Home"].setChecked(category not in ("Videos", "Music"))
        self.sidebar_buttons["Video Library"].setChecked(False)
        self.sidebar_buttons["Music Library"].setChecked(False)
        self.sidebar_buttons["Play Queue"].setChecked(False)
        self.sidebar_buttons["Downloader"].setChecked(False)
        self.sidebar_buttons["Downloaded"].setChecked(False)
        self.sidebar_buttons["Playlists"].setChecked(False)
        self.sidebar_buttons["Settings"].setChecked(False)
        self.active_label = category
        self.set_active_page_label("Home")
        self.active_query = (
            "full-length feature films"
            if category == "Movies"
            else services.HOME_CATEGORY_QUERIES.get(category, "trending videos")
        )
        self.search.clear()
        self.start_feed()

    def show_home_feed(self):
        if not HOME_FEED_ENABLED:
            self.show_video_library()
            return
        self.select_category("All")
        self.return_to_home()

    def show_downloader(self):
        self.content_stack.setCurrentWidget(self.downloader_page)
        self.set_active_page_label("Downloader")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Downloader")

    def show_downloaded(self):
        self.content_stack.setCurrentWidget(self.downloaded_page)
        self.set_active_page_label("Downloaded")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Downloaded")
        self.refresh_downloaded_media()

    def show_video_library(self):
        self.content_stack.setCurrentWidget(self.video_library_page)
        self.set_active_page_label("Video Library")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Video Library")
        self.refresh_video_library()

    def show_music_library(self):
        self.content_stack.setCurrentWidget(self.music_library_page)
        self.set_active_page_label("Music Library")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Music Library")
        self.set_music_library_tab("Songs")
        if self.music_library_entries and not self.music_list_items:
            self.music_library_refresh_after_cached_render = True
            self.render_music_library_items()
        else:
            self.refresh_music_library()

    def refresh_all_libraries(self):
        self.refresh_video_library()
        self.refresh_music_library()
        self.refresh_downloaded_media()

    def show_play_queue(self):
        self.content_stack.setCurrentWidget(self.play_queue_page)
        self.set_active_page_label("Play Queue")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Play Queue")
        self.refresh_play_queue()

    def show_history(self):
        self.content_stack.setCurrentWidget(self.history_page)
        self.set_active_page_label("History")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "History")
        self.refresh_history()

    def show_playlists(self):
        self.content_stack.setCurrentWidget(self.playlists_page)
        self.set_active_page_label("Playlists")
        self.playlist_content_stack.setCurrentIndex(0)
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Playlists")
        if hasattr(self, "playlist_sidebar_list"):
            self.playlist_sidebar_expanded = True
            self.playlist_sidebar_list.show()
            self.playlist_sidebar_expand_button.setArrowType(
                Qt.ArrowType.DownArrow
            )
        self.refresh_playlists()

    def toggle_playlists_page(self):
        on_playlists_page = (
            self.content_stack.currentWidget() is self.playlists_page
        )
        submenu_was_expanded = self.playlist_sidebar_expanded
        self.show_playlists()
        if on_playlists_page and submenu_was_expanded:
            self.toggle_playlist_sidebar()

    def show_settings(self):
        self.content_stack.setCurrentWidget(self.settings_page)
        self.set_active_page_label("Settings")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Settings")

    def refresh_playlists(self, _sort_mode=None):
        if not hasattr(self, "playlist_list"):
            return
        self.update_playlist_grid_size()
        self.playlist_list.clear()
        names = list(self.playlists)
        sort_mode = self.playlist_sort_combo.currentText()
        if sort_mode == "A–Z":
            names.sort(key=str.casefold)
        elif sort_mode == "Z–A":
            names.sort(key=str.casefold, reverse=True)
        else:
            names.reverse()
        for name in names:
            entries = self.playlists.get(name)
            count = len(entries) if isinstance(entries, list) else 0
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            item.setSizeHint(self.playlist_list.gridSize())
            self.playlist_list.addItem(item)

            card = QWidget()
            card.setObjectName("playlistCard")
            card.setFixedSize(
                self.playlist_list.gridSize().width() - 6,
                self.playlist_list.gridSize().height() - 6,
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(8, 8, 8, 7)
            card_layout.setSpacing(5)
            cover = QLabel()
            cover.setObjectName("playlistCardCover")
            cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cover.setFixedHeight(
                self.playlist_grid_cover_height(
                    self.playlist_list.gridSize().width(),
                    self.playlist_list.viewport().height(),
                )
            )
            cover.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
            cover_pixmap = create_playlist_cover(
                name,
                entries,
                200,
                self.playlist_cover_artworks(entries),
            )
            cover.source_pixmap = cover_pixmap
            cover.setPixmap(
                cover_pixmap.scaled(
                    max(1, card.width() - 16),
                    cover.height(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            card_layout.addWidget(cover)

            title = ElidedLabel(name)
            title.setObjectName("playlistCardTitle")
            title.setToolTip(name)
            title.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred,
            )
            count_label = QLabel(
                f"{count} item" if count == 1 else f"{count} items"
            )
            count_label.setObjectName("playlistCardCount")
            card_layout.addWidget(title)
            card_layout.addWidget(count_label)
            self.playlist_list.setItemWidget(item, card)
        has_playlists = bool(names)
        self.playlist_list.setVisible(has_playlists)
        self.playlist_empty_label.setVisible(not has_playlists)
        self.refresh_playlist_sidebar()
        if self.playlists_load_warning:
            self.playlist_status_label.setText(self.playlists_load_warning)

    def playlist_cover_artworks(self, entries):
        artworks = []
        if not isinstance(entries, list):
            return artworks
        seen_albums = set()
        albums_with_art = set()
        for entry in entries:
            metadata = {}
            path_value = None
            if isinstance(entry, dict):
                path_value = entry.get("local_path") or entry.get("path")
                if isinstance(path_value, (str, os.PathLike)):
                    metadata = self.music_library_metadata.get(
                        self.queue_item_key(
                            {"local_path": str(path_value)}
                        ),
                        {},
                    )
                album = entry.get("album") or metadata.get("album")
            else:
                path_value = entry if isinstance(entry, (str, os.PathLike)) else None
                album = None

            album_key = (
                "album",
                str(album).strip().casefold(),
            ) if album else ("item", self.queue_item_key(entry))
            if album_key in albums_with_art:
                continue
            if album_key not in seen_albums:
                if len(seen_albums) == 4:
                    break
                seen_albums.add(album_key)

            pixmap = QPixmap()
            if isinstance(entry, dict):
                thumbnail_url = entry.get("thumbnail") or entry.get(
                    "catalog_poster"
                )
                image = self.model.images.get(thumbnail_url)
                if isinstance(image, QImage) and not image.isNull():
                    pixmap = QPixmap.fromImage(image)
                if pixmap.isNull():
                    path_value = entry.get("local_path") or entry.get("path")
                    if isinstance(path_value, (str, os.PathLike)):
                        path = Path(path_value)
                        candidates = []
                        try:
                            sidecar = services.MediaServices.find_download_thumbnail(
                                path
                            )
                        except OSError:
                            sidecar = None
                        if sidecar is not None:
                            candidates.append(sidecar)
                        try:
                            candidates.append(
                                MusicArtworkWorker.cache_path_for(path)
                            )
                        except OSError:
                            pass
                        for candidate in candidates:
                            pixmap = QPixmap(str(candidate))
                            if not pixmap.isNull():
                                break
            if not pixmap.isNull():
                artworks.append(pixmap)
                albums_with_art.add(album_key)
            if len(artworks) == 4:
                break
        return artworks

    def playlist_detail_cover_size(self):
        return max(
            120,
            min(
                230,
                round(min(self.width() * 0.18, self.height() * 0.28)),
            ),
        )

    def update_playlist_detail_cover_size(self):
        cover = getattr(self, "playlist_detail_cover", None)
        if cover is None:
            return
        size = self.playlist_detail_cover_size()
        if cover.size() != QSize(size, size):
            cover.setFixedSize(size, size)
        pixmap = getattr(cover, "source_pixmap", QPixmap())
        if not pixmap.isNull():
            cover.setPixmap(
                pixmap.scaled(
                    size,
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    @staticmethod
    def playlist_grid_cover_height(cell_width, viewport_height=None):
        height_limit = (
            max(88, viewport_height // 2 - 72)
            if viewport_height is not None
            else 136
        )
        return max(
            88,
            min(136, round(cell_width * 0.55), height_limit),
        )

    def update_playlist_grid_size(self):
        playlist_list = getattr(self, "playlist_list", None)
        if playlist_list is None:
            return
        width = max(1, playlist_list.viewport().width())
        columns = max(1, min(6, width // 180))
        cell_width = max(174, min(240, width // columns - 8))
        cover_height = self.playlist_grid_cover_height(
            cell_width,
            playlist_list.viewport().height(),
        )
        grid_size = QSize(cell_width, max(188, cover_height + 72))
        if playlist_list.gridSize() == grid_size:
            return
        playlist_list.setGridSize(grid_size)
        for index in range(playlist_list.count()):
            item = playlist_list.item(index)
            item.setSizeHint(grid_size)
            card = playlist_list.itemWidget(item)
            if card is None:
                continue
            card.setFixedSize(cell_width - 6, grid_size.height() - 6)
            cover = card.findChild(QLabel, "playlistCardCover")
            if cover is not None:
                cover.setFixedHeight(cover_height)
                pixmap = getattr(cover, "source_pixmap", QPixmap())
                cover.setPixmap(
                    pixmap.scaled(
                        max(1, card.width() - 16),
                        cover.height(),
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        self.update_playlist_detail_cover_size()

    def open_playlist_from_item(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(name, str):
            self.open_playlist_detail(name)

    def open_playlist_detail(self, name):
        if name not in self.playlists:
            self.playlist_status_label.setText(
                "That playlist is no longer available."
            )
            return
        if self.content_stack.currentWidget() is not self.playlists_page:
            self.content_stack.setCurrentWidget(self.playlists_page)
            for sidebar_name, button in self.sidebar_buttons.items():
                button.setChecked(sidebar_name == "Playlists")
            self.set_active_page_label("Playlists")
            self.playlist_sidebar_expanded = True
            self.playlist_sidebar_list.show()
            self.playlist_sidebar_expand_button.setArrowType(
                Qt.ArrowType.DownArrow
            )
        self.current_playlist_name = name
        self.playlist_content_stack.setCurrentIndex(1)
        self.refresh_playlist_sidebar()
        self.refresh_playlist_detail()

    def back_to_playlists(self):
        self.current_playlist_name = None
        self.playlist_content_stack.setCurrentIndex(0)
        self.refresh_playlists()

    def refresh_playlist_detail(self):
        name = self.current_playlist_name
        if name is None or name not in self.playlists:
            self.back_to_playlists()
            return
        entries = self.playlists.get(name)
        if not isinstance(entries, list):
            entries = []
            self.playlists[name] = entries
        self.playlist_detail_title.setText(name)
        count = len(entries)
        self.playlist_detail_count.setText(
            f"{count} item" if count == 1 else f"{count} items"
        )
        if hasattr(self, "playlist_detail_cover"):
            self.playlist_detail_cover.source_pixmap = create_playlist_cover(
                name,
                entries,
                220,
                self.playlist_cover_artworks(entries),
            )
            self.update_playlist_detail_cover_size()
        self.playlist_play_all_button.setEnabled(bool(entries))
        self.playlist_track_list.clear()
        self.playlist_track_list.setVisible(bool(entries))
        self.playlist_detail_empty_label.setVisible(not entries)
        for index, entry in enumerate(entries):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setData(self.PlaylistSelectionRole, False)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsDragEnabled)
            item.setFlags(
                item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setSizeHint(QSize(100, 48))
            self.playlist_track_list.addItem(item)
            resolved = self.resolve_playlist_item(entry)
            path = (
                entry.get("local_path") or entry.get("path")
                if isinstance(entry, dict)
                else entry if isinstance(entry, str) else None
            )
            metadata = {}
            if isinstance(path, (str, os.PathLike)):
                metadata = self.music_library_metadata.get(
                    self.queue_item_key({"local_path": str(path)}),
                    {},
                )
            duration_ms = metadata.get("duration_ms") or (
                entry.get("duration_ms") if isinstance(entry, dict) else None
            )
            entry_title = (
                self.playback_item_title(entry)
                if isinstance(entry, (dict, str))
                else "Unsupported playlist entry"
            )
            artist = metadata.get("artist") or (
                entry.get("artist") if isinstance(entry, dict) else None
            )
            album = metadata.get("album") or (
                entry.get("album") if isinstance(entry, dict) else None
            )
            year = metadata.get("year") or (
                entry.get("year") if isinstance(entry, dict) else None
            )
            genre = metadata.get("genre") or (
                entry.get("genre") if isinstance(entry, dict) else None
            )
            values = (
                (metadata.get("title") or entry_title, 3, "musicTrackTitle"),
                (artist or "Unknown artist", 2, "musicTrackCell"),
                (album or "Unknown album", 2, "musicTrackCell"),
                (year or "—", 1, "musicTrackCell"),
                (genre or "Unknown genre", 2, "musicTrackCell"),
                (
                    HomeWindow.format_time(float(duration_ms) / 1000)
                    if duration_ms
                    else "—",
                    1,
                    "musicTrackCell",
                ),
            )
            row = self.build_music_track_row(
                values,
                lambda _checked=False, selected=index:
                self.play_playlist(self.current_playlist_name, selected),
                f"Play {entry_title}",
                resolved is not None,
                lambda checked, target=item:
                target.setData(self.PlaylistSelectionRole, checked),
                bool(item.data(self.PlaylistSelectionRole)),
                selection_hover_only=True,
                drag_list=self.playlist_track_list,
                drag_item=item,
                playing=self.music_track_item_is_playing(resolved),
            )
            self.playlist_track_list.setItemWidget(item, row)
        self.update_playlist_selection_toolbar()
        self.update_music_track_playing_state()
        self.refresh_playlists()

    def play_playlist_item_from_row(self, item):
        playlist_name = self.current_playlist_name
        if playlist_name is not None:
            self.play_playlist(playlist_name, self.playlist_track_list.row(item))

    def selected_playlist_indices(self):
        return {
            self.playlist_track_list.row(item)
            for item in self.playlist_track_list.selectedItems()
        } | {
            index
            for index in range(self.playlist_track_list.count())
            if self.playlist_track_list.item(index).data(
                self.PlaylistSelectionRole
            )
        }

    def select_all_playlist_items(self, checked):
        for index in range(self.playlist_track_list.count()):
            item = self.playlist_track_list.item(index)
            row = self.playlist_track_list.itemWidget(item)
            checkbox = (
                row.findChild(QCheckBox, "musicTrackSelectionCheckbox")
                if row is not None
                else None
            )
            if checkbox is not None:
                checkbox.setChecked(checked)
            if not checked:
                item.setSelected(False)
        self.update_playlist_selection_toolbar()

    def clear_playlist_selection(self):
        self.playlist_track_list.clearSelection()
        self.select_all_playlist_items(False)

    def update_playlist_selection_toolbar(self):
        if not hasattr(self, "playlist_track_list"):
            return
        indices = self.selected_playlist_indices()
        count = len(indices)
        self.playlist_selection_count.setText(
            f"{count} item{'s' if count != 1 else ''} selected"
        )
        select_all = self.playlist_select_all_checkbox
        was_blocked = select_all.blockSignals(True)
        select_all.setChecked(
            self.playlist_track_list.count() > 0
            and count == self.playlist_track_list.count()
        )
        select_all.blockSignals(was_blocked)
        self.playlist_selection_toolbar.setVisible(count > 0)
        self.playlist_clear_selection_button.setEnabled(count > 0)
        for button in (
            self.playlist_play_selected_button,
            self.playlist_queue_selected_button,
            self.playlist_add_to_button,
            self.playlist_move_up_button,
            self.playlist_move_down_button,
            self.playlist_remove_selected_button,
        ):
            button.setEnabled(count > 0)

    def selected_playable_playlist_items(self):
        name = self.current_playlist_name
        if name is None or name not in self.playlists:
            return []
        entries = self.playlists.get(name)
        if not isinstance(entries, list):
            return []
        return [
            resolved
            for index in sorted(self.selected_playlist_indices())
            if index < len(entries)
            and (resolved := self.resolve_playlist_item(entries[index]))
            is not None
        ]

    def play_selected_playlist_items(self):
        items = self.selected_playable_playlist_items()
        if not items:
            self.playlist_detail_status.setText(
                "No selected playlist items are available to play."
            )
            return False
        self.playback_items = items
        self.playback_index = -1
        self.play_queue_item(0)
        return True

    def queue_selected_playlist_items(self):
        items = self.selected_playable_playlist_items()
        if not items:
            self.playlist_detail_status.setText(
                "No selected playlist items are available to queue."
            )
            return False
        existing = {
            self.queue_item_key(item) for item in self.playback_items
        }
        additions = []
        for item in items:
            key = self.queue_item_key(item)
            if key not in existing:
                additions.append(item)
                existing.add(key)
        if not additions:
            self.playlist_detail_status.setText(
                "Those items are already in the play queue."
            )
            return False
        insert_at = max(0, self.playback_index + 1)
        self.playback_items[insert_at:insert_at] = additions
        self.refresh_play_queue()
        self.show_playlist_detail_message(
            f"Added {len(additions)} item(s) to play next."
        )
        return True

    def add_selected_playlist_items_to_playlist(self):
        name = self.current_playlist_name
        if name is None or name not in self.playlists:
            return False
        entries = self.playlists.get(name)
        selected = self.selected_playlist_indices()
        if not isinstance(entries, list) or not selected:
            return False
        destinations = [
            playlist_name
            for playlist_name in self.playlists
            if playlist_name != name
        ]
        if not destinations:
            self.playlist_detail_status.setText(
                "Create another playlist before copying selected items."
            )
            return False
        destination, accepted = QInputDialog.getItem(
            self,
            "Add to playlist",
            "Choose a playlist:",
            destinations,
            0,
            False,
        )
        if not accepted:
            return False
        items = [entries[index] for index in sorted(selected) if index < len(entries)]
        added = self.add_playlist_items(destination, items)
        return bool(added)

    def remove_selected_playlist_items(self):
        name = self.current_playlist_name
        if name is None or name not in self.playlists:
            return False
        entries = self.playlists.get(name)
        indices = self.selected_playlist_indices()
        if not isinstance(entries, list) or not indices:
            return False
        previous_entries = list(entries)
        for index in sorted(indices, reverse=True):
            if index < len(entries):
                del entries[index]
        if not self.persist_playlists():
            entries[:] = previous_entries
            return False
        self.refresh_playlist_detail()
        self.show_playlist_detail_message("Selected items removed.")
        return True

    def move_selected_playlist_items(self, direction):
        name = self.current_playlist_name
        if name is None or name not in self.playlists or direction not in (-1, 1):
            return False
        entries = self.playlists.get(name)
        selected = self.selected_playlist_indices()
        if not isinstance(entries, list) or not selected:
            return False
        previous_entries = list(entries)
        moved = set(selected)
        indices = sorted(selected, reverse=direction > 0)
        changed = False
        for index in indices:
            target = index + direction
            if (
                target < 0
                or target >= len(entries)
                or target in moved
            ):
                continue
            entries[index], entries[target] = entries[target], entries[index]
            moved.remove(index)
            moved.add(target)
            changed = True
        if not changed:
            return False
        if not self.persist_playlists():
            entries[:] = previous_entries
            return False
        self.refresh_playlist_detail()
        for index in moved:
            if index < self.playlist_track_list.count():
                self.playlist_track_list.item(index).setSelected(True)
        self.show_playlist_detail_message("Playlist order updated.")
        return True

    def persist_playlist_track_order(self):
        name = self.current_playlist_name
        entries = self.playlists.get(name)
        if name is None or not isinstance(entries, list):
            return False
        order = [
            self.playlist_track_list.item(index).data(
                Qt.ItemDataRole.UserRole
            )
            for index in range(self.playlist_track_list.count())
        ]
        if (
            len(order) != len(entries)
            or set(order) != set(range(len(entries)))
        ):
            return False
        reordered = [entries[index] for index in order]
        if reordered == entries:
            return False
        previous_entries = list(entries)
        entries[:] = reordered
        if not self.persist_playlists():
            entries[:] = previous_entries
            self.refresh_playlist_detail()
            return False
        self.refresh_playlist_detail()
        self.show_playlist_detail_message("Playlist order updated.")
        return True

    def persist_playlists(self):
        try:
            services.save_json(services.PLAYLIST_FILE, self.playlists)
        except (OSError, TypeError, ValueError) as error:
            message = f"Couldn't save playlists: {error}"
            self.playlist_status_label.setText(message)
            self.playlist_detail_status.setText(message)
            QMessageBox.warning(self, "Playlist save failed", message)
            return False
        self.playlists_load_warning = ""
        return True

    def create_playlist(self, name=None):
        if name is None:
            name, accepted = QInputDialog.getText(
                self, "New playlist", "Playlist name:"
            )
            if not accepted:
                return False
        name = str(name).strip()
        if not name:
            self.playlist_status_label.setText(
                "Enter a name for the playlist."
            )
            return False
        if name in self.playlists:
            self.playlist_status_label.setText(
                f"A playlist named “{name}” already exists."
            )
            return False
        self.playlists[name] = []
        if not self.persist_playlists():
            del self.playlists[name]
            return False
        self.playlist_status_label.clear()
        self.refresh_playlists()
        self.open_playlist_detail(name)
        return True

    def rename_playlist(self, name):
        if name not in self.playlists:
            return False
        new_name, accepted = QInputDialog.getText(
            self, "Rename playlist", "Playlist name:", text=name
        )
        if not accepted:
            return False
        new_name = new_name.strip()
        if not new_name:
            self.playlist_detail_status.setText(
                "Enter a name for the playlist."
            )
            return False
        if new_name != name and new_name in self.playlists:
            self.playlist_detail_status.setText(
                f"A playlist named “{new_name}” already exists."
            )
            return False
        if new_name == name:
            return True
        previous_playlists = dict(self.playlists)
        entries = self.playlists.pop(name)
        self.playlists[new_name] = entries
        if not self.persist_playlists():
            self.playlists.clear()
            self.playlists.update(previous_playlists)
            return False
        self.current_playlist_name = new_name
        self.refresh_playlists()
        self.refresh_playlist_detail()
        return True

    def delete_playlist(self, name):
        if name not in self.playlists:
            return False
        answer = QMessageBox.question(
            self,
            "Delete playlist",
            f"Delete “{name}” and its playlist entries?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        previous_playlists = dict(self.playlists)
        self.playlists.pop(name)
        if not self.persist_playlists():
            self.playlists.clear()
            self.playlists.update(previous_playlists)
            return False
        self.current_playlist_name = None
        self.playlist_content_stack.setCurrentIndex(0)
        self.refresh_playlists()
        self.show_confirmation_toast(f"Deleted playlist “{name}”.")
        return True

    def resolve_playlist_item(self, item):
        if isinstance(item, dict):
            local_path = item.get("local_path") or item.get("path")
            if local_path:
                if not isinstance(local_path, (str, os.PathLike)):
                    return None
                path = Path(local_path)
                if not path.is_file():
                    return None
                resolved = dict(item)
                resolved["local_path"] = str(path)
                resolved["title"] = item.get("title") or path.stem
                resolved["source"] = item.get("source") or "Local file"
                return resolved
            source = item.get("source")
            if (
                source not in services.PLAYABLE_ONLINE_SOURCES
                or not (item.get("online") or item.get("url") or item.get("webpage_url"))
            ):
                return None
            resolved = dict(item)
            resolved["webpage_url"] = (
                item.get("webpage_url") or item.get("url") or ""
            )
            return resolved
        if isinstance(item, str) and not item.startswith(("http://", "https://")):
            path = Path(item)
            if not path.is_file():
                return None
            return {
                "local_path": str(path),
                "source": "Local file",
                "title": path.stem,
            }
        return None

    def play_playlist(self, name, selected_index=None):
        if name not in self.playlists:
            self.playlist_detail_status.setText(
                "That playlist is no longer available."
            )
            return False
        entries = self.playlists.get(name)
        if not isinstance(entries, list):
            entries = []
        playable_items = []
        original_indices = []
        for index, entry in enumerate(entries):
            resolved = self.resolve_playlist_item(entry)
            if resolved is not None:
                playable_items.append(resolved)
                original_indices.append(index)
        if not playable_items:
            self.playlist_detail_status.setText(
                "This playlist has no available items to play."
            )
            return False
        if selected_index is None:
            target_index = 0
        elif selected_index in original_indices:
            target_index = original_indices.index(selected_index)
        else:
            self.playlist_detail_status.setText(
                "This playlist item is unavailable."
            )
            return False
        unavailable = len(entries) - len(playable_items)
        self.playback_items = playable_items
        self.playback_index = -1
        self.play_queue_status_label.setText(
            f"Playing playlist “{name}”."
            + (f" Skipped {unavailable} unavailable item(s)." if unavailable else "")
        )
        self.refresh_play_queue()
        self.play_queue_item(target_index)
        return True

    @staticmethod
    def playlist_entry_for_storage(item):
        if isinstance(item, str):
            path = Path(item)
            if not path.is_file():
                return None
            return {"path": str(path), "title": path.stem, "online": False}
        if not isinstance(item, dict):
            return None
        local_path = item.get("local_path") or item.get("path")
        if local_path:
            if not isinstance(local_path, (str, os.PathLike)):
                return None
            path = Path(local_path)
            if not path.is_file():
                return None
            stored = {
                "path": str(path),
                "title": item.get("title") or path.stem,
                "online": False,
            }
            for key in ("artist", "album", "year", "genre", "duration_ms"):
                if item.get(key) is not None:
                    stored[key] = item[key]
            return stored
        source = item.get("source")
        if source not in services.PLAYABLE_ONLINE_SOURCES:
            return None
        stored = {"online": True}
        allowed_fields = (
            "id", "source_id", "title", "url", "webpage_url", "thumbnail",
            "source", "instance_url", "provider", "stream_url", "direct_url",
            "download_url", "duration_seconds", "license", "license_url",
        )
        for key in allowed_fields:
            value = item.get(key)
            if isinstance(value, (str, int, float, bool)) or value is None:
                if value is not None:
                    stored[key] = value
        if not (stored.get("url") or stored.get("webpage_url") or stored.get("id")):
            return None
        return stored

    def add_playlist_items(self, name, items):
        entries = self.playlists.get(name)
        if not isinstance(entries, list):
            self.playlist_status_label.setText(
                "That playlist is no longer available."
            )
            return 0
        existing_keys = {self.queue_item_key(entry) for entry in entries}
        additions = []
        for item in items:
            stored = self.playlist_entry_for_storage(item)
            if stored is None:
                continue
            key = self.queue_item_key(stored)
            if key not in existing_keys:
                additions.append(stored)
                existing_keys.add(key)
        if not additions:
            self.playlist_detail_status.setText(
                "No new items were added; unsupported or duplicate items were skipped."
            )
            return 0
        entries.extend(additions)
        if not self.persist_playlists():
            del entries[-len(additions):]
            return 0
        if self.current_playlist_name == name:
            self.refresh_playlist_detail()
        self.refresh_playlists()
        message = f"Added {len(additions)} item(s) to “{name}”."
        if self.current_playlist_name == name:
            self.show_playlist_detail_message(message)
        else:
            self.show_confirmation_toast(message)
        return len(additions)

    def remove_playlist_item(self, index):
        name = self.current_playlist_name
        entries = self.playlists.get(name)
        if not isinstance(entries, list) or not 0 <= index < len(entries):
            return False
        removed = entries.pop(index)
        if not self.persist_playlists():
            entries.insert(index, removed)
            return False
        self.refresh_playlist_detail()
        self.show_playlist_detail_message("Removed item from playlist.")
        return True

    def move_playlist_item(self, index, offset):
        name = self.current_playlist_name
        entries = self.playlists.get(name)
        target = index + offset
        if (
            not isinstance(entries, list)
            or not 0 <= index < len(entries)
            or not 0 <= target < len(entries)
        ):
            return False
        entries[index], entries[target] = entries[target], entries[index]
        if not self.persist_playlists():
            entries[index], entries[target] = entries[target], entries[index]
            return False
        self.refresh_playlist_detail()
        self.show_playlist_detail_message("Playlist order updated.")
        return True

    def save_playlist_item(self, item):
        choices = list(self.playlists)
        new_playlist_label = "+ New playlist..."
        choices.append(new_playlist_label)
        selected, accepted = QInputDialog.getItem(
            self,
            "Save to playlist",
            "Choose a playlist:",
            choices,
            0,
            False,
        )
        if not accepted:
            return
        if selected == new_playlist_label:
            name, name_accepted = QInputDialog.getText(
                self, "New playlist", "Playlist name:"
            )
            if not name_accepted or not self.create_playlist(name):
                return
            selected = name.strip()
        added = self.add_playlist_items(selected, [item])
        if not added:
            self.playlist_status_label.setText(
                self.playlist_detail_status.text()
            )

    def add_local_audio_to_playlist(self):
        name = self.current_playlist_name
        if name not in self.playlists:
            return
        patterns = " ".join(
            f"*{extension}" for extension in sorted(services.AUDIO_FILE_EXTENSIONS)
        )
        paths, _selected_filter = QFileDialog.getOpenFileNames(
            self,
            "Add local audio",
            str(Path.home()),
            f"Audio files ({patterns});;All files (*)",
        )
        if not paths:
            return
        entries = [
            {"path": path, "title": Path(path).stem, "online": False}
            for path in paths
        ]
        self.add_playlist_items(name, entries)

    def search_feed(self):
        if not HOME_FEED_ENABLED:
            self.show_home_feed()
            return
        query = self.search.text().strip()
        if len(query) < 2:
            self.status.setText("Enter at least 2 characters to search.")
            self.status.show()
            return
        for button in self.category_buttons.values():
            button.setChecked(False)
        self.sidebar_buttons["Home"].setChecked(True)
        self.sidebar_buttons["Video Library"].setChecked(False)
        self.sidebar_buttons["Music Library"].setChecked(False)
        self.sidebar_buttons["Play Queue"].setChecked(False)
        self.sidebar_buttons["Downloader"].setChecked(False)
        self.sidebar_buttons["Downloaded"].setChecked(False)
        self.sidebar_buttons["Playlists"].setChecked(False)
        self.sidebar_buttons["Settings"].setChecked(False)
        self.active_label = "Search"
        self.active_query = query
        self.start_feed()

    def fetch_download_formats(self):
        url = self.download_url_input.text().strip()
        parsed_url = QUrl(url)
        if (
            parsed_url.scheme().lower() not in ("http", "https")
            or not parsed_url.host()
            or parsed_url.userName()
            or parsed_url.password()
        ):
            self.download_status_label.setText(
                "Enter a valid HTTP or HTTPS media link."
            )
            return
        if is_youtube_download_url(url):
            self.download_status_label.setText(
                YOUTUBE_DOWNLOAD_DISABLED_MESSAGE
            )
            return

        self.download_fetch_request_id += 1
        request_id = self.download_fetch_request_id
        self.current_download_url = url
        self.current_download_formats = []
        self.download_format_combo.clear()
        self.download_format_combo.setEnabled(False)
        self.add_download_button.setEnabled(False)
        self.fetch_formats_button.setEnabled(False)
        self.download_status_label.setText("Checking available formats…")
        worker = DownloadFormatWorker(request_id, url)
        worker.signals.loaded.connect(self.download_formats_loaded)
        worker.signals.failed.connect(self.download_formats_failed)
        self.download_pool.start(worker)

    def paste_download_link(self):
        url = QApplication.clipboard().text().strip()
        if not url:
            self.download_status_label.setText(
                "Copy a video link first, then choose Paste & inspect."
            )
            return
        self.download_url_input.setText(url)
        self.fetch_download_formats()

    def invalidate_download_formats(self):
        if (
            not self.current_download_url
            or self.download_url_input.text().strip() == self.current_download_url
        ):
            return
        self.download_fetch_request_id += 1
        self.current_download_url = ""
        self.current_download_title = ""
        self.current_download_formats = []
        self.download_format_combo.clear()
        self.download_format_combo.setEnabled(False)
        self.add_download_button.setEnabled(False)
        self.fetch_formats_button.setEnabled(True)
        self.download_status_label.setText(
            "The link changed; check its formats again."
        )

    def download_formats_loaded(self, request_id, url, title, choices):
        if (
            request_id != self.download_fetch_request_id
            or url != self.current_download_url
            or url != self.download_url_input.text().strip()
        ):
            return
        self.fetch_formats_button.setEnabled(True)
        self.current_download_url = url
        self.current_download_title = title
        self.current_download_formats = choices
        self.download_format_combo.clear()
        for choice in choices:
            self.download_format_combo.addItem(choice["label"], choice)
        self.download_format_combo.setEnabled(bool(choices))
        self.add_download_button.setEnabled(bool(choices))
        self.download_status_label.setText(
            f"Formats ready for {title}."
            if choices
            else "No downloadable formats were found."
        )

    def download_formats_failed(self, request_id, message):
        if request_id != self.download_fetch_request_id:
            return
        self.fetch_formats_button.setEnabled(True)
        self.download_format_combo.clear()
        self.download_format_combo.setEnabled(False)
        self.add_download_button.setEnabled(False)
        self.download_status_label.setText(
            f"Couldn't load formats: {message}"
        )

    def queue_selected_download(self):
        choice = self.download_format_combo.currentData()
        if not self.current_download_url or not isinstance(choice, dict):
            self.download_status_label.setText(
                "Load a media link and choose a format first."
            )
            return

        estimated_size = choice.get("estimated_size")
        if (
            isinstance(estimated_size, (int, float))
            and not isinstance(estimated_size, bool)
            and estimated_size > 100 * 1024 * 1024
        ):
            answer = QMessageBox.question(
                self,
                "Large download",
                f"The selected format is estimated at "
                f"{services.format_size(estimated_size)}. This is over 100 MB "
                "and may use a lot of data. Add it to the download queue?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.download_status_label.setText("Download canceled.")
                return

        job = {
            "url": self.current_download_url,
            "title": self.current_download_title or "Media",
            "format": choice["format"],
            "format_label": choice["label"],
            "is_playlist": choice.get("is_playlist", False),
        }
        self.enqueue_download_job(job)

    def add_download_queue_item(self, job):
        job_id = job["id"]
        text = f"{job['title']} · {job['format_label']} — Queued"
        item = QListWidgetItem(text)
        self.download_queue_list.addItem(item)

        row = QWidget()
        row.setObjectName("downloadQueueItemWidget")
        row.setMinimumHeight(42)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(8, 4, 8, 4)
        row_layout.setSpacing(6)

        label = QLabel(text)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        row_layout.addWidget(label, 1)

        pause_button = QPushButton("Pause")
        pause_button.setObjectName("downloadPauseButton")
        pause_button.setEnabled(False)
        pause_button.setToolTip("Pause this active download")
        pause_button.clicked.connect(
            lambda _checked=False, selected_id=job_id:
            self.toggle_download_pause(selected_id)
        )
        row_layout.addWidget(pause_button)

        delete_button = QPushButton("Delete")
        delete_button.setObjectName("downloadDeleteButton")
        delete_button.setToolTip(
            "Cancel this download or remove it from the queue"
        )
        delete_button.clicked.connect(
            lambda _checked=False, selected_id=job_id:
            self.delete_download(selected_id)
        )
        row_layout.addWidget(delete_button)

        self.download_queue_list.setItemWidget(item, row)
        item.setSizeHint(row.sizeHint())
        self.download_job_items[job_id] = item
        self.download_job_labels[job_id] = label
        self.download_job_pause_buttons[job_id] = pause_button
        self.download_job_delete_buttons[job_id] = delete_button
        return item

    def set_download_queue_item_text(self, job_id, text):
        item = self.download_job_items.get(job_id)
        if item is not None:
            item.setText(text)
        label = self.download_job_labels.get(job_id)
        if label is not None:
            label.setText(text)
            if item is not None:
                row = self.download_queue_list.itemWidget(item)
                if row is not None:
                    item.setSizeHint(row.sizeHint())

    def remove_download_queue_item(self, job_id):
        item = self.download_job_items.pop(job_id, None)
        row_widget = (
            self.download_queue_list.itemWidget(item)
            if item is not None
            else None
        )
        if item is not None:
            row = self.download_queue_list.row(item)
            if row >= 0:
                self.download_queue_list.takeItem(row)
        if row_widget is not None:
            row_widget.deleteLater()
        self.download_job_labels.pop(job_id, None)
        self.download_job_pause_buttons.pop(job_id, None)
        self.download_job_delete_buttons.pop(job_id, None)

    def enqueue_download_job(self, job):
        self.download_job_id += 1
        job = dict(job)
        job["id"] = self.download_job_id
        job["paused"] = False
        job["progress_message"] = "Starting"
        self.add_download_queue_item(job)
        self.download_jobs_queue.append(job)
        self.download_status_label.setText(
            f"Added to queue: {job['title']}."
        )
        self.update_download_queue_count()
        self.start_next_download()

    def start_next_download(self):
        if self.active_download_job is not None or not self.download_jobs_queue:
            return
        job = self.download_jobs_queue.pop(0)
        self.active_download_job = job
        self.set_download_queue_item_text(
            job["id"],
            f"{job['title']} · {job['format_label']} — Starting",
        )
        pause_button = self.download_job_pause_buttons.get(job["id"])
        if pause_button is not None:
            pause_button.setText("Pause")
            pause_button.setEnabled(True)
        self.download_status_label.setText(f"Downloading {job['title']}…")
        self.download_progress_label.setText("Preparing download…")
        self.download_progress_bar.setRange(0, 0)

        worker = DownloadWorker(job, self.download_folder)
        self.active_download_worker = worker
        worker.signals.progress.connect(self.download_progress)
        worker.signals.completed.connect(self.download_completed)
        worker.signals.failed.connect(self.download_failed)
        worker.signals.cancelled.connect(self.download_cancelled)
        self.download_pool.start(worker)
        self.update_download_queue_count()

    def download_progress(self, job_id, percent, message):
        job = self.active_download_job
        if job is None or job["id"] != job_id:
            return
        if job.get("paused"):
            return
        if percent < 0:
            self.download_progress_bar.setRange(0, 0)
        else:
            self.download_progress_bar.setRange(0, 100)
            self.download_progress_bar.setValue(percent)
        self.download_progress_label.setText(message)
        job["progress_message"] = message
        self.set_download_queue_item_text(
            job_id,
            f"{job['title']} · {job['format_label']} — {message}"
        )

    def download_completed(self, job_id, output_dir):
        job = self.active_download_job
        if job is None or job["id"] != job_id:
            return
        if job_id in self.download_deleting_jobs:
            self.download_deleting_jobs.discard(job_id)
            self.remove_download_queue_item(job_id)
            self.download_status_label.setText(
                "The download finished before it could be canceled; "
                "the completed file was kept."
            )
            self.active_download_job = None
            self.active_download_worker = None
            self.update_download_queue_count()
            QTimer.singleShot(0, self.refresh_downloaded_media)
            QTimer.singleShot(0, self.start_next_download)
            return
        self.add_history(job["title"], "download")
        self.set_download_queue_item_text(
            job_id,
            f"{job['title']} · {job['format_label']} — Complete"
        )
        pause_button = self.download_job_pause_buttons.get(job_id)
        if pause_button is not None:
            pause_button.setEnabled(False)
        self.download_progress_bar.setRange(0, 100)
        self.download_progress_bar.setValue(100)
        self.download_progress_label.setText("Download complete")
        self.download_status_label.setText(
            f"Saved {job['title']} to {output_dir}"
        )
        self.active_download_job = None
        self.active_download_worker = None
        self.update_download_queue_count()
        QTimer.singleShot(0, self.refresh_downloaded_media)
        QTimer.singleShot(0, self.start_next_download)

    def download_failed(self, job_id, message):
        job = self.active_download_job
        if job is None or job["id"] != job_id:
            return
        if job_id in self.download_deleting_jobs:
            self.download_cancelled(job_id)
            return
        failure_detail = " ".join(message.split())
        forbidden_hint = ""
        if re.search(r"HTTP Error 403\b", failure_detail, re.IGNORECASE):
            forbidden_hint = (
                "The source refused this media request. Reload the formats "
                "and retry; if the 403 persists, the source is restricting "
                "this download."
            )
        display_detail = failure_detail
        if forbidden_hint:
            display_detail += f" — {forbidden_hint}"
        self.set_download_queue_item_text(
            job_id,
            f"{job['title']} · {job['format_label']} — Failed: "
            f"{display_detail}"
        )
        queue_item = self.download_job_items.get(job_id)
        if queue_item is not None:
            queue_item.setToolTip(message)
            queue_item.setForeground(QColor(self.theme_colors()["error"]))
        label = self.download_job_labels.get(job_id)
        if label is not None:
            label.setToolTip(message)
            label.setStyleSheet(
                f"color: {self.theme_colors()['error']};"
            )
        pause_button = self.download_job_pause_buttons.get(job_id)
        if pause_button is not None:
            pause_button.setEnabled(False)
        self.download_progress_bar.setRange(0, 100)
        self.download_progress_bar.setValue(0)
        self.download_progress_label.setText("Download failed")
        status_detail = message
        if forbidden_hint:
            status_detail += f"\n\n{forbidden_hint}"
        self.download_status_label.setText(f"Download failed: {status_detail}")
        self.active_download_job = None
        self.active_download_worker = None
        self.update_download_queue_count()
        QTimer.singleShot(0, self.start_next_download)

    def toggle_download_pause(self, job_id):
        job = self.active_download_job
        worker = self.active_download_worker
        if job is None or job["id"] != job_id or worker is None:
            return False
        pause_button = self.download_job_pause_buttons.get(job_id)
        if job.get("paused"):
            job["paused"] = False
            worker.resume()
            job["progress_message"] = "Resuming…"
            self.set_download_queue_item_text(
                job_id,
                f"{job['title']} · {job['format_label']} — Resuming…",
            )
            self.download_progress_label.setText("Resuming download…")
            if pause_button is not None:
                pause_button.setText("Pause")
                pause_button.setToolTip("Pause this active download")
            return True

        job["paused"] = True
        worker.pause()
        progress = job.get("progress_message")
        suffix = f" — Paused · {progress}" if progress else " — Paused"
        self.set_download_queue_item_text(
            job_id,
            f"{job['title']} · {job['format_label']}{suffix}",
        )
        self.download_progress_label.setText("Download paused")
        if pause_button is not None:
            pause_button.setText("Resume")
            pause_button.setToolTip("Resume this download")
        return True

    def delete_download(self, job_id):
        job = self.active_download_job
        if job is not None and job["id"] == job_id:
            self.download_deleting_jobs.add(job_id)
            if self.active_download_worker is not None:
                self.active_download_worker.cancel()
            self.remove_download_queue_item(job_id)
            self.download_progress_label.setText("Canceling download…")
            self.download_status_label.setText(
                f"Canceling download: {job['title']}…"
            )
            self.update_download_queue_count()
            return True

        queued_job = next(
            (queued for queued in self.download_jobs_queue
             if queued["id"] == job_id),
            None,
        )
        if queued_job is not None:
            self.download_jobs_queue = [
                queued for queued in self.download_jobs_queue
                if queued["id"] != job_id
            ]
            self.remove_download_queue_item(job_id)
            self.download_status_label.setText(
                f"Removed queued download: {queued_job['title']}."
            )
            self.update_download_queue_count()
            return True

        if job_id in self.download_job_items:
            self.remove_download_queue_item(job_id)
            self.download_status_label.setText(
                "Removed download from the queue. Completed files are kept."
            )
            return True
        return False

    def download_cancelled(self, job_id):
        job = self.active_download_job
        if job is None or job["id"] != job_id:
            return
        deleting = job_id in self.download_deleting_jobs
        self.download_deleting_jobs.discard(job_id)
        if deleting:
            self.remove_download_queue_item(job_id)
            self.download_status_label.setText(
                f"Canceled download: {job['title']}."
            )
        else:
            self.set_download_queue_item_text(
                job_id,
                f"{job['title']} · {job['format_label']} — Canceled",
            )
            pause_button = self.download_job_pause_buttons.get(job_id)
            if pause_button is not None:
                pause_button.setEnabled(False)
            self.download_status_label.setText(
                f"Canceled download: {job['title']}."
            )
        self.download_progress_bar.setRange(0, 100)
        self.download_progress_bar.setValue(0)
        self.download_progress_label.setText("Download canceled")
        self.active_download_job = None
        self.active_download_worker = None
        self.update_download_queue_count()
        QTimer.singleShot(0, self.start_next_download)

    def update_download_queue_count(self):
        active = 1 if self.active_download_job is not None else 0
        queued = len(self.download_jobs_queue)
        if active and queued:
            text = f"{active} active · {queued} queued"
        elif active:
            text = "1 active"
        elif queued:
            text = f"{queued} queued"
        else:
            text = "Queue empty"
        self.download_queue_count.setText(text)

    def choose_download_folder(self):
        selected = QFileDialog.getExistingDirectory(
            self,
            "Choose download folder",
            str(self.download_folder),
        )
        if not selected:
            return
        if not self.save_download_folder_preference(selected):
            return
        self.download_status_label.setText(
            f"New downloads will be saved to {self.download_folder}."
        )

    def open_download_folder(self):
        self.download_folder.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.download_folder))
        ):
            self.download_status_label.setText(
                "Couldn't open the download folder."
            )

    def refresh_downloaded_media(self):
        self.downloaded_scan_id += 1
        request_id = self.downloaded_scan_id
        self.downloaded_refresh_button.setEnabled(False)
        self.downloaded_status_label.setText("Scanning downloaded media…")
        self.downloaded_status_label.show()
        worker = DownloadedMediaWorker(
            request_id,
            (
                self.download_folder,
                services.DOWNLOAD_DIR,
                services.LEGACY_DOWNLOAD_DIR,
            ),
            extensions=services.SUPPORTED_MEDIA_EXTENSIONS,
        )
        worker.signals.loaded.connect(self.downloaded_media_loaded)
        worker.signals.failed.connect(self.downloaded_media_failed)
        self.thread_pool.start(worker)

    def refresh_video_library(self):
        self.video_library_scan_id += 1
        request_id = self.video_library_scan_id
        self.video_library_refresh_button.setEnabled(False)
        self.video_library_status_label.clear()
        if not self.video_library_list.count():
            self.video_library_empty_label.setText("Scanning local video folders…")
            self.video_library_empty_label.show()
        worker = DownloadedMediaWorker(
            request_id,
            self.video_library_locations,
            recursive=True,
        )
        worker.signals.loaded.connect(self.video_library_loaded)
        worker.signals.failed.connect(self.video_library_failed)
        self.thread_pool.start(worker)

    def set_video_library_tab(self, label):
        for tab_label, button in self.video_library_tabs.items():
            button.setChecked(tab_label == label)
        if label == "Video folders":
            if self.video_library_folder_filter:
                self.video_library_folder_detail_header.show()
                self.video_library_stack.setCurrentWidget(
                    self.video_library_results_stack
                )
                self.render_video_library_items()
            else:
                self.video_library_folder_detail_header.hide()
                folders_page = self.video_library_stack.widget(1)
                self.video_library_stack.setCurrentWidget(folders_page)
                self.refresh_video_library_folder_view()
        else:
            self.video_library_folder_filter = ""
            self.video_library_folder_detail_header.hide()
            self.video_library_stack.setCurrentWidget(
                self.video_library_results_stack
            )
            self.render_video_library_items()
        self.update_video_library_actions(None, None)
        self.update_video_library_selection_toolbar()

    def focus_video_library_search(self):
        self.video_library_search_input.show()
        self.video_library_search_input.setFocus()

    def refresh_video_library_folder_view(self):
        if not hasattr(self, "video_library_folders_list"):
            return
        self.video_library_folders_list.clear()
        folder_entries = []
        roots = []
        for value in self.video_library_locations:
            root = Path(value).expanduser()
            if not root.is_dir():
                continue
            roots.append(root)
            try:
                children = sorted(
                    (
                        child for child in root.iterdir()
                        if child.is_dir()
                    ),
                    key=lambda child: child.name.casefold(),
                )
            except OSError:
                logging.warning(
                    "Couldn't list video library folder %s",
                    root,
                    exc_info=True,
                )
                continue
            folder_entries.extend((root, child) for child in children)
            if not children and any(
                Path(entry["path"]).parent == root
                for entry in self.video_library_entries
            ):
                folder_entries.append((root, root))

        if len(roots) == 1:
            self.video_library_folders_root_label.setText(
                f"{roots[0].name or roots[0]}  {roots[0]}"
            )
        elif roots:
            self.video_library_folders_root_label.setText(
                f"Video folders in {len(roots)} library locations"
            )
        else:
            self.video_library_folders_root_label.clear()

        for _root, folder in folder_entries:
            folder_path = str(folder)
            count = len(self.video_library_entries_in_folder(folder_path))
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, folder_path)
            item.setData(Qt.ItemDataRole.UserRole + 1, count)
            item.setToolTip(folder_path)
            item.setSizeHint(QSize(194, 168))
            self.video_library_folders_list.addItem(item)
            card = VideoLibraryFolderCard(
                folder_path,
                count,
                self.theme_colors()["secondary_text"],
            )
            card.clicked.connect(
                lambda _checked=False, selected=item:
                self.open_video_library_folder_from_row(selected)
            )
            card.selection_checkbox.toggled.connect(
                lambda checked, selected=item:
                selected.setSelected(checked)
            )
            card.play_button.clicked.connect(
                lambda _checked=False, path=folder_path:
                self.play_video_library_folder(path)
            )
            card.more_button.clicked.connect(
                lambda _checked=False, path=folder_path, button=card.more_button:
                self.show_video_library_folder_menu(path, button)
            )
            self.video_library_folders_list.setItemWidget(item, card)
        has_folders = self.video_library_folders_list.count() > 0
        self.video_library_folders_list.setVisible(has_folders)
        self.video_library_folders_empty_label.setVisible(not has_folders)
        self.video_library_folders_root_label.setVisible(bool(roots))

    def open_video_library_folder_from_row(self, item):
        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        return self.open_video_library_folder(path)

    def open_video_library_folder(self, folder):
        path = Path(folder)
        if not path.is_dir():
            self.video_library_status_label.setText(
                "This video folder is no longer available."
            )
            return False
        self.video_library_folder_filter = str(path)
        self.video_library_folder_title.setText(path.name or str(path))
        root = next(
            (
                Path(value)
                for value in self.video_library_locations
                if self.video_path_is_inside_folder(str(path), value)
            ),
            path.parent,
        )
        self.video_library_folder_breadcrumb.setText(
            f"Video folders ({root.name or root})  ›"
        )
        self.video_library_search_input.clear()
        self.video_library_folder_detail_header.show()
        self.video_library_stack.setCurrentWidget(
            self.video_library_results_stack
        )
        self.render_video_library_items()
        return True

    @staticmethod
    def video_path_is_inside_folder(media_path, folder):
        media_path = os.path.normcase(os.path.abspath(media_path))
        folder = os.path.normcase(os.path.abspath(folder))
        try:
            return os.path.commonpath((media_path, folder)) == folder
        except ValueError:
            return False

    def video_library_entries_in_folder(self, folder):
        return [
            entry
            for entry in self.video_library_entries
            if self.video_path_is_inside_folder(entry["path"], folder)
        ]

    def back_to_video_library_folders(self):
        self.video_library_folder_filter = ""
        self.video_library_folder_detail_header.hide()
        self.video_library_list.clearSelection()
        self.video_checked_paths.clear()
        self.video_library_stack.setCurrentWidget(
            self.video_library_stack.widget(1)
        )
        self.refresh_video_library_folder_view()
        self.render_video_library_items()
        self.update_video_library_selection_toolbar()

    def open_video_library_folder_in_explorer(self, folder):
        path = Path(folder)
        if not path.is_dir():
            self.video_library_status_label.setText(
                "This video folder is no longer available."
            )
            return False
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.video_library_status_label.setText(
                "Couldn't open this video folder."
            )
            return False
        return True

    def sort_video_library_entries(self, entries):
        entries = list(entries)
        sort_mode = self.video_library_sort_combo.currentText()
        if sort_mode == "Name A–Z":
            entries.sort(
                key=lambda entry: Path(entry["path"]).name.casefold()
            )
        elif sort_mode == "Name Z–A":
            entries.sort(
                key=lambda entry: Path(entry["path"]).name.casefold(),
                reverse=True,
            )
        elif sort_mode == "Oldest first":
            entries.sort(key=lambda entry: entry["mtime_ns"])
        elif sort_mode == "Duration":
            entries.sort(
                key=lambda entry: (
                    self.video_library_metadata.get(
                        self.queue_item_key(
                            {"local_path": entry["path"]}
                        ),
                        {},
                    ).get("duration_ms") is None,
                    -(
                        self.video_library_metadata.get(
                            self.queue_item_key(
                                {"local_path": entry["path"]}
                            ),
                            {},
                        ).get("duration_ms")
                        or 0
                    ),
                    Path(entry["path"]).name.casefold(),
                )
            )
        else:
            entries.sort(
                key=lambda entry: entry["mtime_ns"],
                reverse=True,
            )
        return entries

    def play_video_library_folder(self, folder):
        if not Path(folder).is_dir():
            self.video_library_status_label.setText(
                "This video folder is no longer available."
            )
            return False
        entries = self.video_library_entries_in_folder(folder)
        if not entries:
            self.video_library_status_label.setText(
                "No videos are available in this folder."
            )
            return False
        entries = self.sort_video_library_entries(entries)
        self.playback_items = [
            {
                "local_path": str(entry["path"]),
                "source": "Local video",
                "title": Path(entry["path"]).stem,
            }
            for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)
        return True

    def show_video_library_folder_menu(self, folder, button):
        menu = QMenu(self)
        browse_action = menu.addAction("Browse in KielPlay")
        play_action = menu.addAction("Play all videos")
        explorer_action = menu.addAction("Open in File Explorer")
        selected = menu.exec(
            button.mapToGlobal(QPoint(0, button.height()))
        )
        if selected == browse_action:
            self.open_video_library_folder(folder)
        elif selected == play_action:
            self.play_video_library_folder(folder)
        elif selected == explorer_action:
            self.open_video_library_folder_in_explorer(folder)

    def video_library_loaded(self, request_id, entries, inaccessible):
        if request_id != self.video_library_scan_id:
            return
        self.video_library_refresh_button.setEnabled(True)
        self.video_library_entries = entries
        current_entries = {
            self.queue_item_key({"local_path": entry["path"]}): entry
            for entry in entries
        }
        self.video_library_metadata = {
            key: metadata
            for key, metadata in self.video_library_metadata.items()
            if key in current_entries
            and metadata.get("mtime_ns") == current_entries[key]["mtime_ns"]
            and metadata.get("size") == current_entries[key]["size"]
        }
        current_paths = {
            str(entry["path"]) for entry in entries
        }
        self.refresh_video_library_folder_view()
        self.video_checked_paths.intersection_update(current_paths)
        self.video_metadata_pending.clear()
        self.video_metadata_signals.clear()
        for entry in entries:
            key = self.queue_item_key({"local_path": entry["path"]})
            metadata = self.video_library_metadata.get(key)
            if metadata is None or metadata.get("thumbnail") is None:
                self.video_metadata_pending.add(key)
        self.video_library_items = {}
        self.render_video_library_items()
        QTimer.singleShot(0, self.request_visible_video_metadata)
        self.video_library_status_label.setText(
            f"{inaccessible} file or folder entries couldn't be read."
            if inaccessible else ""
        )

    def video_library_failed(self, request_id, message):
        if request_id != self.video_library_scan_id:
            return
        self.video_library_refresh_button.setEnabled(True)
        self.video_library_status_label.setText(
            f"Couldn't scan local videos: {message}"
        )

    @staticmethod
    def format_video_library_duration(duration_ms):
        total_seconds = max(0, int(duration_ms / 1000))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        parts = []
        if hours:
            parts.append(
                f"{hours} hour" if hours == 1 else f"{hours} hours"
            )
        if minutes:
            parts.append(
                f"{minutes} min" if minutes == 1 else f"{minutes} mins"
            )
        if not parts:
            parts.append(
                f"{seconds} sec" if seconds == 1 else f"{seconds} secs"
            )
        return " ".join(parts)

    def video_entry_text(self, entry):
        path = str(entry["path"])
        key = self.queue_item_key({"local_path": path})
        metadata = self.video_library_metadata.get(key, {})
        duration_ms = metadata.get("duration_ms")
        duration = (
            self.format_video_library_duration(duration_ms)
            if duration_ms
            else (
                "Duration unavailable"
                if key not in self.video_metadata_pending
                else "Reading duration…"
            )
        )
        title = metadata.get("title") or entry["title"]
        return (
            f"{title}\n{duration} · {entry['extension']} · "
            f"{services.format_size(entry['size'])}"
        )

    def render_video_library_items(self, _value=None):
        if not hasattr(self, "video_library_list"):
            return
        selected_paths = set(self.video_checked_paths) | {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.video_library_list.selectedItems()
        }
        query = self.video_library_search_input.text().strip().casefold()
        folder_entries = (
            self.video_library_entries_in_folder(
                self.video_library_folder_filter
            )
            if self.video_library_folder_filter
            else self.video_library_entries
        )
        entries = [
            entry for entry in folder_entries
            if query in Path(entry["path"]).name.casefold()
            or query in str(entry["title"]).casefold()
        ]
        entries = self.sort_video_library_entries(entries)
        self.video_library_list.clear()
        self.video_library_items = {}
        for entry in entries:
            path = str(entry["path"])
            key = self.queue_item_key({"local_path": path})
            item = QListWidgetItem(self.video_entry_text(entry))
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setData(
                VideoLibraryCardDelegate.TitleRole,
                self.video_library_metadata.get(key, {}).get("title")
                or entry["title"],
            )
            item.setData(
                VideoLibraryCardDelegate.DurationRole,
                self.video_entry_text(entry).splitlines()[-1].split(" · ")[0],
            )
            item.setToolTip(path)
            item.setSizeHint(QSize(238, 198))
            thumbnail = self.video_library_metadata.get(key, {}).get("thumbnail")
            if isinstance(thumbnail, QImage) and not thumbnail.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(thumbnail)))
            self.video_library_list.addItem(item)
            self.video_library_items[key] = item
            if path in selected_paths:
                item.setSelected(True)

        total = len(folder_entries)
        visible = len(entries)
        self.video_library_count_label.setText(
            f"{visible} of {total} videos"
            if query
            else f"{total} video" if total == 1 else f"{total} videos"
        )
        has_entries = bool(entries)
        self.video_library_results_stack.setCurrentWidget(
            self.video_library_list if has_entries
            else self.video_library_empty_label
        )
        self.video_library_empty_label.setText(
            "No videos are stored in this folder."
            if self.video_library_folder_filter and not query
            else "No local videos found.\nAdd video folders in Settings, then refresh."
            if not self.video_library_folder_filter and not query
            else "No videos match your search."
        )
        self.update_video_library_actions(
            self.video_library_list.currentItem(), None
        )
        self.update_video_library_selection_toolbar()
        QTimer.singleShot(0, self.request_visible_video_metadata)

    def request_visible_video_metadata(self):
        if not hasattr(self, "video_library_list"):
            return
        viewport = self.video_library_list.viewport().rect()
        active_requests = {
            key for (_request_id, key) in self.video_metadata_signals
        }
        for index in range(self.video_library_list.count()):
            item = self.video_library_list.item(index)
            if not self.video_library_list.visualItemRect(item).intersects(
                viewport
            ):
                continue
            path = item.data(Qt.ItemDataRole.UserRole)
            key = self.queue_item_key({"local_path": path})
            if key not in self.video_metadata_pending or key in active_requests:
                continue
            worker = VideoMetadataWorker(self.video_library_scan_id, path)
            worker_key = (self.video_library_scan_id, key)
            self.video_metadata_signals[worker_key] = worker.signals
            worker.signals.loaded.connect(self.video_metadata_loaded)
            self.video_metadata_pool.start(worker)
            active_requests.add(key)

    def video_metadata_loaded(
        self, request_id, media_path, duration_ms, thumbnail
    ):
        key = self.queue_item_key({"local_path": media_path})
        signals = self.video_metadata_signals.pop((request_id, key), None)
        if signals is not None:
            signals.deleteLater()
        if request_id != self.video_library_scan_id:
            return
        self.video_metadata_pending.discard(key)
        entry = next(
            (
                value for value in self.video_library_entries
                if self.queue_item_key({"local_path": value["path"]}) == key
            ),
            None,
        )
        if entry is None:
            return
        metadata = {
            "mtime_ns": entry["mtime_ns"],
            "size": entry["size"],
            "duration_ms": duration_ms,
            "thumbnail": thumbnail,
        }
        self.video_library_metadata[key] = metadata
        item = self.video_library_items.get(key)
        if item is not None:
            item.setText(self.video_entry_text(entry))
            item.setData(
                VideoLibraryCardDelegate.TitleRole,
                self.video_library_metadata[key].get("title") or entry["title"],
            )
            item.setData(
                VideoLibraryCardDelegate.DurationRole,
                self.video_entry_text(entry)
                .splitlines()[-1]
                .split(" · ")[0],
            )
            if isinstance(thumbnail, QImage) and not thumbnail.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(thumbnail)))
        if self.video_library_sort_combo.currentText() == "Duration":
            self.render_video_library_items()
        else:
            QTimer.singleShot(0, self.request_visible_video_metadata)

    def update_video_library_actions(self, _current, _previous):
        self.video_library_play_button.setEnabled(
            self.video_library_stack.currentWidget()
            is self.video_library_results_stack
            and self.video_library_list.count() > 0
        )

    def selected_video_library_entries(self):
        selected_paths = self.video_checked_paths
        query = self.video_library_search_input.text().strip().casefold()
        return [
            entry
            for entry in self.video_library_entries
            if str(entry["path"]) in selected_paths
            and (
                query in Path(entry["path"]).name.casefold()
                or query in str(entry["title"]).casefold()
            )
        ]

    def update_video_library_selection_toolbar(self):
        if not hasattr(self, "video_library_list"):
            return
        visible_items = [
            self.video_library_list.item(index)
            for index in range(self.video_library_list.count())
        ]
        visible_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in visible_items
        }
        selected_visible_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in visible_items
            if item.isSelected()
        }
        self.video_checked_paths.difference_update(visible_paths)
        self.video_checked_paths.update(selected_visible_paths)

        selected_count = len(self.selected_video_library_entries())
        self.video_selection_count_label.setText(
            f"{selected_count} video"
            f"{'s' if selected_count != 1 else ''} selected"
        )
        select_all = self.video_select_all_checkbox
        was_blocked = select_all.blockSignals(True)
        select_all.setChecked(
            bool(visible_items)
            and len(selected_visible_paths) == len(visible_items)
        )
        select_all.blockSignals(was_blocked)
        self.video_library_selection_toolbar.setVisible(
            selected_count > 0
            and self.video_library_stack.currentWidget()
            is self.video_library_results_stack
        )
        self.video_clear_selection_button.setEnabled(selected_count > 0)
        self.video_play_selected_button.setEnabled(selected_count > 0)
        self.video_queue_next_button.setEnabled(selected_count > 0)
        self.video_clipchamp_button.setEnabled(selected_count == 1)
        self.video_add_to_playlist_button.setEnabled(selected_count > 0)
        self.video_properties_button.setEnabled(selected_count == 1)

    def select_all_visible_videos(self, checked):
        was_blocked = self.video_library_list.blockSignals(True)
        for index in range(self.video_library_list.count()):
            self.video_library_list.item(index).setSelected(checked)
        self.video_library_list.blockSignals(was_blocked)
        self.update_video_library_selection_toolbar()

    def clear_video_selection(self):
        self.video_checked_paths.clear()
        was_blocked = self.video_library_list.blockSignals(True)
        self.video_library_list.clearSelection()
        self.video_library_list.blockSignals(was_blocked)
        self.update_video_library_selection_toolbar()

    def video_item_for_entry(self, entry):
        path = str(entry["path"])
        key = self.queue_item_key({"local_path": path})
        metadata = self.video_library_metadata.get(key, {})
        item = {
            "local_path": path,
            "source": "Local video",
            "title": metadata.get("title") or entry["title"],
        }
        duration_ms = metadata.get("duration_ms")
        if duration_ms:
            item["duration_seconds"] = duration_ms / 1000
        return item

    def play_selected_video_library_items(self):
        entries = self.selected_video_library_entries()
        if not entries:
            return
        self.playback_items = [
            self.video_item_for_entry(entry) for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def queue_selected_video_library_items_next(self):
        items = [
            self.video_item_for_entry(entry)
            for entry in self.selected_video_library_entries()
        ]
        existing = {self.queue_item_key(item) for item in self.playback_items}
        additions = []
        for item in items:
            key = self.queue_item_key(item)
            if key not in existing:
                additions.append(item)
                existing.add(key)
        if not additions:
            if items:
                self.video_library_status_label.setText(
                    "Those videos are already in the play queue."
                )
            return
        insert_at = max(0, self.playback_index + 1)
        self.playback_items[insert_at:insert_at] = additions
        self.refresh_play_queue()
        self.show_confirmation_toast(
            f"Added {len(additions)} video(s) to play next."
        )

    def add_video_selection_to_playlist(self):
        entries = self.selected_video_library_entries()
        if not entries:
            return
        new_playlist_label = "+ New playlist..."
        choices = [*self.playlists, new_playlist_label]
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Add videos to playlist")
        dialog.setLabelText("Choose a playlist:")
        dialog.setComboBoxItems(choices)
        dialog.setComboBoxEditable(False)
        dialog.setMinimumSize(QSize(400, 220))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dialog.textValue()
        if selected == new_playlist_label:
            name, accepted = QInputDialog.getText(
                self, "New playlist", "Playlist name:"
            )
            if not accepted or not self.create_playlist(name):
                return
            selected = name.strip()
        added = self.add_playlist_items(
            selected,
            [self.video_item_for_entry(entry) for entry in entries],
        )
        if not added:
            self.video_library_status_label.setText(
                self.playlist_detail_status.text()
            )

    def edit_selected_video_with_clipchamp(self):
        entries = self.selected_video_library_entries()
        if len(entries) != 1:
            return
        path = Path(entries[0]["path"])
        self.launch_video_with_clipchamp(path)

    def show_selected_video_properties(self):
        entries = self.selected_video_library_entries()
        if len(entries) == 1:
            self.show_media_properties(self.video_item_for_entry(entries[0]))

    def play_video_library_item_from_row(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            self.play_video_library_media(path)

    def play_selected_video_library_item(self):
        item = self.video_library_list.currentItem()
        if item is not None:
            self.play_video_library_item_from_row(item)

    def play_all_video_library_items(self):
        paths = [
            str(self.video_library_list.item(index).data(
                Qt.ItemDataRole.UserRole
            ))
            for index in range(self.video_library_list.count())
        ]
        if not paths:
            self.video_library_status_label.setText(
                "No videos are available to play."
            )
            return
        self.playback_items = [
            {
                "local_path": path,
                "source": "Local video",
                "title": Path(path).stem,
            }
            for path in paths
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def play_video_library_media(self, media_path):
        path = Path(media_path)
        if not path.is_file():
            self.video_library_status_label.setText(
                "This video is no longer available."
            )
            self.refresh_video_library()
            return False
        self.play_home_item({
            "local_path": str(path),
            "source": "Local video",
            "title": path.stem,
        })
        return True

    def show_video_library_context_menu(self, position):
        item = self.video_library_list.itemAt(position)
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        media = {
            "local_path": path,
            "source": "Local video",
            "title": Path(path).stem,
        }
        menu = QMenu(self)
        play_action = menu.addAction("Play now")
        queue_action = menu.addAction("Add to play queue")
        playlist_action = menu.addAction("Save to playlist")
        folder_action = menu.addAction("Open file location")
        selected = menu.exec(
            self.video_library_list.viewport().mapToGlobal(position)
        )
        if selected == play_action:
            self.play_video_library_media(path)
        elif selected == queue_action:
            self.enqueue_home_item(media)
        elif selected == playlist_action:
            self.save_playlist_item(media)
        elif selected == folder_action:
            self.open_video_library_file_location(path)

    def open_video_library_file_location(self, media_path):
        path = Path(media_path)
        if not path.is_file():
            self.video_library_status_label.setText(
                "This video is no longer available."
            )
            return False
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            self.video_library_status_label.setText(
                "Couldn't open the video's folder."
            )
            return False
        return True

    def load_music_library_cache(self):
        cache_path = Path(services.MEDIA_LIBRARY_CACHE_FILE)
        try:
            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], {}
        except (OSError, json.JSONDecodeError) as error:
            self.music_library_cache_warning = (
                f"Couldn't read the saved music index: {error}"
            )
            logging.warning(
                self.music_library_cache_warning,
                exc_info=True,
            )
            return [], {}

        if not isinstance(cache_data, dict):
            self.music_library_cache_warning = (
                "The saved music index is invalid; it will be rebuilt."
            )
            logging.warning(self.music_library_cache_warning)
            return [], {}
        self.media_library_cache_data = cache_data
        saved_music = cache_data.get("music")
        if saved_music is None:
            return [], {}
        if not isinstance(saved_music, dict):
            self.music_library_cache_warning = (
                "The saved music index is invalid; it will be rebuilt."
            )
            logging.warning(self.music_library_cache_warning)
            return [], {}

        saved_locations = saved_music.get("locations")
        if not isinstance(saved_locations, list):
            return [], {}
        normalized_saved = {
            os.path.normcase(os.path.abspath(str(path)))
            for path in saved_locations
            if isinstance(path, str)
        }
        normalized_current = {
            os.path.normcase(os.path.abspath(str(path)))
            for path in self.music_library_locations
        }
        if normalized_saved != normalized_current:
            return [], {}

        raw_entries = saved_music.get("entries")
        raw_metadata = saved_music.get("metadata")
        if not isinstance(raw_entries, list) or not isinstance(
            raw_metadata, dict
        ):
            self.music_library_cache_warning = (
                "The saved music index is incomplete; it will be rebuilt."
            )
            logging.warning(self.music_library_cache_warning)
            return [], {}

        entries = []
        metadata = {}
        for raw_entry in raw_entries:
            if not isinstance(raw_entry, dict):
                continue
            path_value = raw_entry.get("path")
            size = raw_entry.get("size")
            modified = raw_entry.get("modified")
            mtime_ns = raw_entry.get("mtime_ns")
            if (
                not isinstance(path_value, str)
                or not path_value.strip()
                or Path(path_value).suffix.lower()
                not in services.AUDIO_FILE_EXTENSIONS
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size < 0
                or not isinstance(modified, (int, float))
                or isinstance(modified, bool)
                or not math.isfinite(modified)
                or not isinstance(mtime_ns, int)
                or isinstance(mtime_ns, bool)
                or mtime_ns < 0
            ):
                continue

            path = Path(path_value)
            key = self.music_entry_key(path)
            entry = {
                "path": path,
                "title": path.stem,
                "extension": path.suffix.upper().lstrip("."),
                "size": size,
                "modified": float(modified),
                "mtime_ns": mtime_ns,
            }
            entries.append(entry)

            raw_track_metadata = raw_metadata.get(key)
            if not isinstance(raw_track_metadata, dict):
                continue
            if (
                raw_track_metadata.get("mtime_ns") != mtime_ns
                or raw_track_metadata.get("size") != size
            ):
                continue
            track_metadata = {
                field: raw_track_metadata[field]
                for field in ("title", "artist", "album", "year", "genre")
                if isinstance(raw_track_metadata.get(field), str)
            }
            duration_ms = raw_track_metadata.get("duration_ms")
            if (
                isinstance(duration_ms, int)
                and not isinstance(duration_ms, bool)
                and duration_ms >= 0
            ):
                track_metadata["duration_ms"] = duration_ms
            track_metadata["mtime_ns"] = mtime_ns
            track_metadata["size"] = size
            metadata[key] = track_metadata

        entries.sort(key=lambda entry: entry["modified"], reverse=True)
        return entries, metadata

    def save_music_library_cache(self):
        saved_music = {
            "locations": list(self.music_library_locations),
            "entries": [
                {
                    **entry,
                    "path": str(entry["path"]),
                }
                for entry in self.music_library_entries
            ],
            "metadata": self.music_library_metadata,
        }
        cache_data = dict(self.media_library_cache_data)
        cache_data["version"] = 1
        cache_data["music"] = saved_music
        try:
            services.save_json(services.MEDIA_LIBRARY_CACHE_FILE, cache_data)
        except (OSError, TypeError, ValueError) as error:
            self.music_library_cache_warning = (
                f"Couldn't save the music index: {error}"
            )
            logging.warning(
                self.music_library_cache_warning,
                exc_info=True,
            )
            self.music_library_status_label.setText(
                self.music_library_cache_warning
            )
            return False
        self.media_library_cache_data = cache_data
        self.music_library_cache_warning = ""
        return True

    def refresh_music_library(self):
        self.music_library_scan_id += 1
        request_id = self.music_library_scan_id
        self.music_album_artworks.clear()
        self.music_album_artwork_requests.clear()
        self.music_album_artwork_targets.clear()
        self.music_library_scan_in_progress = True
        self.music_library_content_changed = False
        self.music_library_render_generation += 1
        self.music_library_render_state = None
        self.music_metadata_total = 0
        self.music_library_refresh_button.setEnabled(False)
        self.music_library_list.setUpdatesEnabled(True)
        self.music_library_status_label.clear()
        self.set_music_library_loading(
            True,
            "Scanning local music folders…",
            preserve_content=bool(self.music_list_items),
        )
        worker = DownloadedMediaWorker(
            request_id,
            self.music_library_locations,
            recursive=True,
            extensions=services.AUDIO_FILE_EXTENSIONS,
        )
        worker.signals.loaded.connect(self.music_library_loaded)
        worker.signals.failed.connect(self.music_library_failed)
        self.thread_pool.start(worker)

    def set_music_library_loading(
        self,
        loading,
        message=None,
        preserve_content=False,
    ):
        if message:
            self.music_library_loading_label.setText(message)
        self.music_library_spinner.set_loading(loading)
        self.music_library_loading_widget.setVisible(loading)
        if loading and not preserve_content:
            self.music_library_list.hide()
            self.music_library_empty_label.hide()
            self.music_shuffle_button.setEnabled(False)
        elif loading:
            self.music_library_list.show()
            self.music_library_empty_label.hide()
            self.music_shuffle_button.setEnabled(
                bool(self.music_library_entries)
            )

    def set_music_library_tab(self, label):
        self.set_music_album_detail_mode(False)
        for tab_label, button in self.music_library_tabs.items():
            button.setChecked(tab_label == label)
        if label == "Albums":
            self.music_album_filter = ""
            self.music_album_view = True
            self.music_artist_view = False
            self.music_artist_filter = ""
            self.music_library_list.hide()
            self.music_album_grid.show()
            self.music_artist_scroll.hide()
            self.music_library_header_row.hide()
            self.render_music_album_grid()
        elif label == "Artists":
            self.music_album_filter = ""
            self.music_album_view = False
            self.music_artist_view = True
            self.music_artist_filter = ""
            self.music_album_grid.hide()
            self.music_library_list.hide()
            self.music_artist_scroll.show()
            self.music_library_header_row.hide()
            self.music_group_combo.setCurrentText("No grouping")
            self.render_music_artist_grid()
        else:
            self.music_album_filter = ""
            self.music_album_view = False
            self.music_artist_view = False
            self.music_artist_filter = ""
            self.music_album_grid.hide()
            self.music_artist_scroll.hide()
            self.music_group_combo.setCurrentText("No grouping")
            self.refresh_music_genre_options()
            render_key = self.music_library_render_key()
            render_state = self.music_library_render_state
            if (
                render_state is not None
                and render_state.get("render_key") == render_key
            ):
                self.music_library_list.show()
            elif self.music_library_rendered_key != render_key:
                self.render_music_library_items()
            else:
                self.show_cached_music_library_items()

    def set_music_album_detail_mode(self, enabled):
        self.music_library_header_widget.setVisible(not enabled)
        self.music_library_browser_controls_widget.setVisible(not enabled)
        self.music_album_detail_widget.setVisible(enabled)
        if enabled:
            for widget in (
                self.music_selection_toolbar,
                self.music_library_status_label,
                self.music_library_loading_widget,
                self.music_library_empty_label,
                self.music_library_header_row,
                self.music_library_list,
                self.music_album_grid,
                self.music_artist_scroll,
            ):
                widget.hide()

    def music_artist_name_for_entry(self, entry):
        metadata = self.music_library_metadata.get(
            self.music_entry_key(entry["path"]),
            {},
        )
        return str(metadata.get("artist") or "Unknown artist").strip()

    def music_artist_entries(self, artist):
        query = self.music_search_input.text().strip().casefold()
        return [
            entry
            for entry in self.music_library_entries
            if self.music_artist_name_for_entry(entry).casefold()
            == artist.casefold()
            and self.music_entry_matches_search(entry, query)
        ]

    @staticmethod
    def music_artist_section(name):
        first_character = name[:1].upper()
        if first_character.isalpha():
            return first_character
        if first_character.isdigit():
            return "#"
        return "&"

    def render_music_artist_grid(self):
        if not hasattr(self, "music_artist_content_layout"):
            return
        while self.music_artist_content_layout.count():
            item = self.music_artist_content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        query = self.music_search_input.text().strip().casefold()
        artists = {}
        for entry in self.music_library_entries:
            if not self.music_entry_matches_search(entry, query):
                continue
            artist = self.music_artist_name_for_entry(entry)
            artists.setdefault(artist, []).append(entry)

        content_width = max(
            1,
            self.music_artist_content.width()
            or self.music_artist_scroll.viewport().width(),
        )
        columns = max(1, (content_width + 8) // 192)
        self.music_artist_columns = columns
        grouped_artists = {}
        for artist in artists:
            section = self.music_artist_section(artist)
            grouped_artists.setdefault(section, []).append(artist)

        def section_sort_key(section):
            if section == "&":
                return (0, "")
            if section == "#":
                return (1, "")
            return (2, section)

        self.music_artist_cards = {}
        for section in sorted(grouped_artists, key=section_sort_key):
            heading = QLabel(section)
            heading.setObjectName("musicArtistSectionLabel")
            self.music_artist_content_layout.addWidget(heading)
            artist_grid = QWidget(self.music_artist_content)
            artist_grid_layout = QGridLayout(artist_grid)
            artist_grid_layout.setContentsMargins(0, 0, 0, 0)
            artist_grid_layout.setHorizontalSpacing(8)
            artist_grid_layout.setVerticalSpacing(8)
            for index, artist in enumerate(
                sorted(grouped_artists[section], key=str.casefold)
            ):
                card = MusicArtistCard(artist, artist_grid)
                card.clicked.connect(
                    lambda _checked=False, name=artist:
                    self.open_music_artist(name)
                )
                card.play_button.clicked.connect(
                    lambda _checked=False, name=artist:
                    self.play_music_artist(name)
                )
                card.more_button.clicked.connect(
                    lambda _checked=False, name=artist, button=card.more_button:
                    self.show_music_artist_menu(name, button)
                )
                artist_grid_layout.addWidget(
                    card,
                    index // columns,
                    index % columns,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                )
                self.music_artist_cards[artist.casefold()] = card
            self.music_artist_content_layout.addWidget(artist_grid)
        self.music_artist_content_layout.addStretch(1)
        has_artists = bool(artists)
        self.music_artist_scroll.setVisible(has_artists)
        if hasattr(self, "music_library_empty_label"):
            self.music_library_empty_label.setText(
                "No local artists found.\nAdd music folders in Settings, then refresh."
                if not query
                else "No artists match your search."
            )
            self.music_library_empty_label.setVisible(not has_artists)
        self.music_library_count_label.setText(
            f"{len(artists)} artist" if len(artists) == 1
            else f"{len(artists)} artists"
        )
        self.music_library_count_label.show()

    def resize_music_artist_grid(self):
        if not getattr(self, "music_artist_view", False):
            return
        content_width = max(
            1,
            self.music_artist_content.width()
            or self.music_artist_scroll.viewport().width(),
        )
        columns = max(1, (content_width + 8) // 192)
        if columns != self.music_artist_columns:
            self.render_music_artist_grid()

    def open_music_artist(self, artist):
        self.music_artist_filter = artist
        self.music_artist_view = True
        self.music_artist_scroll.hide()
        self.music_album_grid.hide()
        self.music_library_list.show()
        self.music_group_combo.setCurrentText("No grouping")
        self.render_music_library_items()

    def play_music_artist(self, artist):
        entries = self.music_artist_entries(artist)
        if not entries:
            return
        self.playback_items = [
            self.music_item_for_entry(entry) for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def show_music_artist_menu(self, artist, button):
        menu = QMenu(self)
        play_action = menu.addAction("Play artist")
        queue_action = menu.addAction("Play next")
        selected_action = menu.exec(
            button.mapToGlobal(QPoint(0, button.height()))
        )
        if selected_action == play_action:
            self.play_music_artist(artist)
        elif selected_action == queue_action:
            self.queue_music_entries_next(self.music_artist_entries(artist))

    def render_music_album_grid(self):
        if not hasattr(self, "music_album_grid"):
            return
        self.music_album_grid.clear()
        self.music_album_cover_labels = {}
        albums = {}
        for entry in self.music_library_entries:
            metadata = self.music_library_metadata.get(
                self.music_entry_key(entry["path"]),
                {},
            )
            album = str(metadata.get("album") or "Unknown album").strip()
            albums.setdefault(album, []).append(entry)

        for album in sorted(albums, key=str.casefold):
            entries = albums[album]
            representative_path = str(entries[0]["path"])
            album_key = album.casefold()
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, album)
            item.setData(Qt.ItemDataRole.UserRole + 1, representative_path)
            item.setToolTip(album)
            item.setSizeHint(QSize(220, 286))
            self.music_album_grid.addItem(item)

            card = MusicAlbumCard(album)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 10, 10, 12)
            card_layout.setSpacing(8)
            cover = QLabel()
            cover.setObjectName("musicAlbumCover")
            cached_artwork = self.music_album_artworks.get(album_key)
            if cached_artwork and cached_artwork[0] == representative_path:
                cover_pixmap = QPixmap.fromImage(cached_artwork[1])
            else:
                cover_pixmap = create_playlist_cover(album, entries, 200)
            cover.setPixmap(
                cover_pixmap.scaled(
                    200,
                    200,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cover.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            card_layout.addWidget(cover)
            title = QLabel(album)
            title.setStyleSheet("font-size: 16px; font-weight: 800;")
            title.setWordWrap(True)
            title.setMaximumHeight(38)
            title.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            card_layout.addWidget(title)
            count = len(entries)
            count_label = QLabel(
                f"{count} song" if count == 1 else f"{count} songs"
            )
            count_label.setObjectName("muted")
            count_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            card_layout.addWidget(count_label)
            card.clicked.connect(
                lambda _checked=False, selected=item:
                self.open_music_album_from_card(selected)
            )
            self.music_album_grid.setItemWidget(item, card)
            self.music_album_cover_labels[album_key] = (
                representative_path,
                cover,
            )

        self.music_album_grid.setVisible(bool(albums))
        self.music_library_empty_label.setVisible(not albums)
        self.music_library_empty_label.setText(
            "No local albums found.\nAdd music folders in Settings, then refresh."
        )
        self.music_library_count_label.setText(
            f"{len(albums)} album" if len(albums) == 1
            else f"{len(albums)} albums"
        )
        self.music_library_count_label.show()
        QTimer.singleShot(0, self.request_visible_music_album_artwork)

    def music_album_entries(self, album):
        return [
            entry
            for entry in self.music_library_entries
            if str(
                self.music_library_metadata.get(
                    self.music_entry_key(entry["path"]),
                    {},
                ).get("album")
                or "Unknown album"
            ).strip() == album
        ]

    def render_music_album_detail(self):
        album = self.music_album_filter
        if not album:
            return
        entries = self.music_album_entries(album)
        if not entries:
            self.set_music_library_tab("Albums")
            return

        album_key = album.casefold()
        representative_path = str(entries[0]["path"])
        cached_artwork = self.music_album_artworks.get(album_key)
        if cached_artwork and cached_artwork[0] == representative_path:
            cover_pixmap = QPixmap.fromImage(cached_artwork[1])
        else:
            cover_pixmap = create_playlist_cover(album, entries, 230)
        self.music_album_detail_cover.setPixmap(
            cover_pixmap.scaled(
                230,
                230,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.music_album_detail_title.setText(album)

        album_metadata = [
            self.music_library_metadata.get(
                self.music_entry_key(entry["path"]),
                {},
            )
            for entry in entries
        ]
        artists = sorted({
            str(metadata.get("artist") or "").strip()
            for metadata in album_metadata
            if str(metadata.get("artist") or "").strip()
        }, key=str.casefold)
        self.music_album_detail_artist.setText(
            artists[0] if len(artists) == 1
            else "Various artists" if artists
            else "Unknown artist"
        )
        years = sorted({
            str(metadata.get("year") or "").strip()
            for metadata in album_metadata
            if str(metadata.get("year") or "").strip()
        })
        genres = sorted({
            str(metadata.get("genre") or "").strip()
            for metadata in album_metadata
            if str(metadata.get("genre") or "").strip()
        }, key=str.casefold)
        summary = []
        if years:
            summary.append(years[0] if len(years) == 1 else "Various years")
        if genres:
            summary.append(
                genres[0] if len(genres) == 1 else "Various genres"
            )
        summary.append(
            f"{len(entries)} song" if len(entries) == 1
            else f"{len(entries)} songs"
        )
        duration_ms = sum(
            max(0, int(metadata.get("duration_ms") or 0))
            for metadata in album_metadata
        )
        if duration_ms:
            summary.append(
                f"{HomeWindow.format_time(duration_ms / 1000)} run time"
            )
        self.music_album_detail_summary.setText(" • ".join(summary))

        self.music_album_detail_tracks.clear()
        for entry, metadata in zip(entries, album_metadata):
            title = metadata.get("title") or entry["title"]
            duration = metadata.get("duration_ms")
            values = (
                (title, 3, "musicTrackTitle"),
                (metadata.get("artist") or "Unknown artist", 2, "musicTrackCell"),
                (metadata.get("year") or "—", 1, "musicTrackCell"),
                (metadata.get("album") or album, 2, "musicTrackCell"),
                (
                    HomeWindow.format_time(duration / 1000)
                    if duration
                    else "—",
                    1,
                    "musicTrackCell",
                ),
            )
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, str(entry["path"]))
            item.setSizeHint(QSize(100, 48))
            self.music_album_detail_tracks.addItem(item)
            row = self.build_music_track_row(
                values,
                lambda _checked=False, selected=entry:
                self.play_music_library_entry(selected),
                f"Play {title}",
                playing=self.music_track_item_is_playing(
                    {"local_path": str(entry["path"])}
                ),
            )
            self.music_album_detail_tracks.setItemWidget(item, row)

        has_entries = bool(entries)
        self.music_album_play_button.setEnabled(has_entries)
        self.music_album_shuffle_button.setEnabled(has_entries)
        self.music_album_add_button.setEnabled(has_entries)
        self.music_album_edit_button.setEnabled(has_entries)
        self.update_music_track_playing_state()

    def play_music_album(self, shuffle=False):
        entries = self.music_album_entries(self.music_album_filter)
        if not entries:
            return
        if shuffle:
            random.shuffle(entries)
        self.playback_items = [
            self.music_item_for_entry(entry) for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def play_music_album_track_from_row(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        entry = next(
            (
                candidate for candidate in self.music_album_entries(
                    self.music_album_filter
                )
                if str(candidate["path"]) == str(path)
            ),
            None,
        )
        if entry is not None:
            self.play_music_library_entry(entry)

    def show_music_album_add_menu(self):
        entries = self.music_album_entries(self.music_album_filter)
        if not entries:
            return
        menu = QMenu(self)
        queue_action = menu.addAction("Play next")
        playlist_action = menu.addAction("Add to playlist")
        selected_action = menu.exec(
            self.music_album_add_button.mapToGlobal(
                QPoint(0, self.music_album_add_button.height())
            )
        )
        if selected_action == queue_action:
            self.queue_music_entries_next(entries)
        elif selected_action == playlist_action:
            self.add_music_entries_to_playlist(entries)

    def edit_music_album_info(self):
        album = self.music_album_filter
        entries = self.music_album_entries(album)
        if not entries:
            return
        first_metadata = self.music_library_metadata.get(
            self.music_entry_key(entries[0]["path"]),
            {},
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit album information")
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        album_input = QLineEdit(album)
        artist_input = QLineEdit(
            str(first_metadata.get("artist") or "")
        )
        year_input = QLineEdit(str(first_metadata.get("year") or ""))
        genre_input = QLineEdit(str(first_metadata.get("genre") or ""))
        form.addRow("Album", album_input)
        form.addRow("Artist", artist_input)
        form.addRow("Year", year_input)
        form.addRow("Genre", genre_input)
        layout.addLayout(form)
        note = QLabel(
            "Changes are saved to the KielPlay library index; audio files "
            "are not modified."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        changed_fields = {
            "album": album_input.text().strip(),
            "artist": artist_input.text().strip(),
            "year": year_input.text().strip(),
            "genre": genre_input.text().strip(),
        }
        original_metadata = {}
        for entry in entries:
            key = self.music_entry_key(entry["path"])
            metadata = self.music_library_metadata.setdefault(key, {})
            original_metadata[key] = dict(metadata)
            for field, value in changed_fields.items():
                if value:
                    metadata[field] = value
                else:
                    metadata.pop(field, None)

        if not self.save_music_library_cache():
            for key, metadata in original_metadata.items():
                self.music_library_metadata[key] = metadata
            QMessageBox.warning(
                self,
                "Couldn't save album information",
                self.music_library_cache_warning,
            )
            return

        self.music_library_data_revision += 1
        new_album = changed_fields["album"] or "Unknown album"
        if new_album.casefold() != album.casefold():
            cached_artwork = self.music_album_artworks.pop(album.casefold(), None)
            if cached_artwork:
                self.music_album_artworks[new_album.casefold()] = cached_artwork
            self.music_album_filter = new_album
        self.render_music_album_detail()

    def request_visible_music_album_artwork(self):
        if (
            not hasattr(self, "music_album_grid")
            or self.music_album_grid.isHidden()
        ):
            return
        viewport = self.music_album_grid.viewport().rect()
        for index in range(self.music_album_grid.count()):
            item = self.music_album_grid.item(index)
            if not self.music_album_grid.visualItemRect(item).intersects(
                viewport
            ):
                continue
            album = item.data(Qt.ItemDataRole.UserRole)
            path = item.data(Qt.ItemDataRole.UserRole + 1)
            if not isinstance(album, str) or not isinstance(path, str):
                continue
            album_key = album.casefold()
            cached_artwork = self.music_album_artworks.get(album_key)
            if cached_artwork and cached_artwork[0] == path:
                continue
            if album_key in self.music_album_artwork_requests:
                continue
            self.music_album_artwork_request_id += 1
            request_id = self.music_album_artwork_request_id
            worker = MusicArtworkWorker(request_id, path, allow_online=False)
            self.music_album_artwork_signals[request_id] = worker.signals
            self.music_album_artwork_targets[request_id] = (
                album_key,
                path,
            )
            self.music_album_artwork_requests[album_key] = request_id
            worker.signals.loaded.connect(
                self.music_album_artwork_loaded
            )
            worker.signals.failed.connect(
                self.music_album_artwork_failed
            )
            self.thread_pool.start(worker)

    def music_album_artwork_loaded(self, request_id, media_path, image):
        signals = self.music_album_artwork_signals.pop(request_id, None)
        if signals is not None:
            signals.deleteLater()
        target = self.music_album_artwork_targets.pop(request_id, None)
        if target is None:
            return
        album_key, expected_path = target
        if self.music_album_artwork_requests.get(album_key) != request_id:
            return
        self.music_album_artwork_requests.pop(album_key, None)
        if str(media_path) != expected_path or image.isNull():
            return
        self.music_album_artworks[album_key] = (
            expected_path,
            image.copy(),
        )
        detail_entries = self.music_album_entries(
            self.music_album_filter
        ) if self.music_album_filter else []
        if (
            self.music_album_filter.casefold() == album_key
            and detail_entries
            and str(detail_entries[0]["path"]) == expected_path
        ):
            self.music_album_detail_cover.setPixmap(
                QPixmap.fromImage(image).scaled(
                    230,
                    230,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        current_cover = self.music_album_cover_labels.get(album_key)
        if current_cover is None or current_cover[0] != expected_path:
            return
        current_cover[1].setPixmap(
            QPixmap.fromImage(image).scaled(
                200,
                200,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.music_album_grid.viewport().update()

    def music_album_artwork_failed(self, request_id, media_path, message):
        signals = self.music_album_artwork_signals.pop(request_id, None)
        if signals is not None:
            signals.deleteLater()
        target = self.music_album_artwork_targets.pop(request_id, None)
        if target is None:
            return
        album_key, _expected_path = target
        if self.music_album_artwork_requests.get(album_key) == request_id:
            self.music_album_artwork_requests.pop(album_key, None)
        logging.debug(
            "Couldn't load album artwork from %s: %s",
            media_path,
            message,
        )

    def open_music_album_from_card(self, item):
        album = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(album, str):
            return
        self.music_album_filter = album
        self.music_album_view = True
        self.music_group_combo.setCurrentText("No grouping")
        self.render_music_album_detail()
        self.set_music_album_detail_mode(True)

    def focus_music_library_search(self):
        self.music_search_input.show()
        self.music_search_input.setFocus()

    def refresh_music_genre_options(self):
        if not hasattr(self, "music_genre_combo"):
            return
        selected = self.music_genre_combo.currentText()
        genres = sorted({
            str(metadata.get("genre")).strip()
            for metadata in self.music_library_metadata.values()
            if metadata.get("genre") and str(metadata.get("genre")).strip()
        }, key=str.casefold)
        options = ["All genres", *genres]
        previous_blocked = self.music_genre_combo.blockSignals(True)
        self.music_genre_combo.clear()
        self.music_genre_combo.addItems(options)
        if selected in options:
            self.music_genre_combo.setCurrentText(selected)
        else:
            self.music_genre_combo.setCurrentText("All genres")
        self.music_genre_combo.blockSignals(previous_blocked)

    def music_library_loaded(self, request_id, entries, inaccessible):
        if request_id != self.music_library_scan_id:
            return
        self.music_library_scan_in_progress = False
        previous_entries = {
            self.music_entry_key(entry["path"]): entry
            for entry in self.music_library_entries
        }
        current_entries = {
            self.music_entry_key(entry["path"]): entry
            for entry in entries
        }
        self.music_library_content_changed = (
            previous_entries.keys() != current_entries.keys()
            or any(
                previous_entries[key]["mtime_ns"]
                != current_entries[key]["mtime_ns"]
                or previous_entries[key]["size"] != current_entries[key]["size"]
                for key in previous_entries.keys() & current_entries.keys()
            )
        )
        self.music_library_entries = entries
        self.music_library_metadata = {
            key: metadata
            for key, metadata in self.music_library_metadata.items()
            if key in current_entries
            and metadata.get("mtime_ns") == current_entries[key]["mtime_ns"]
            and metadata.get("size") == current_entries[key]["size"]
        }
        if self.music_library_content_changed:
            self.music_library_data_revision += 1
        self.music_library_inaccessible = inaccessible
        self.music_metadata_pending.clear()
        workers = []
        for entry in entries:
            path = str(entry["path"])
            key = self.music_entry_key(path)
            if key in self.music_library_metadata:
                continue
            self.music_metadata_pending.add(key)
            worker = MusicMetadataWorker(request_id, path)
            worker_key = (request_id, key)
            self.music_metadata_signals[worker_key] = worker.signals
            worker.signals.loaded.connect(self.music_metadata_loaded)
            workers.append(worker)
        self.music_metadata_total = len(self.music_metadata_pending)
        self.music_library_status_label.setText(
            f"{inaccessible} file or folder entries couldn't be read."
            if inaccessible else ""
        )
        if self.music_metadata_pending:
            self.set_music_library_loading(
                True,
                f"Reading details for 0 of "
                f"{self.music_metadata_total} songs…",
                preserve_content=bool(self.music_list_items),
            )
            for worker in workers:
                self.thread_pool.start(worker)
        else:
            self.save_music_library_cache()
            if not self.music_library_content_changed and self.music_list_items:
                self.set_music_library_loading(False)
                self.music_library_refresh_button.setEnabled(True)
                self.music_shuffle_button.setEnabled(bool(entries))
                self.update_music_selection_toolbar()
                self.update_music_track_playing_state()
            else:
                self.render_music_library_items()

    def music_library_failed(self, request_id, message):
        if request_id != self.music_library_scan_id:
            return
        self.music_library_scan_in_progress = False
        self.music_metadata_pending.clear()
        self.music_library_refresh_button.setEnabled(True)
        self.music_library_list.setUpdatesEnabled(True)
        self.music_library_status_label.setText(
            f"Couldn't scan local music: {message}"
        )
        self.set_music_library_loading(False)
        has_existing_tracks = bool(self.music_list_items)
        self.music_library_list.setVisible(has_existing_tracks)
        self.music_library_empty_label.setVisible(not has_existing_tracks)
        if not has_existing_tracks:
            self.music_library_empty_label.setText(
                "Couldn't scan local music folders."
            )

    @staticmethod
    def music_entry_key(path):
        return HomeWindow.queue_item_key({"local_path": str(path)})

    def music_entry_text(self, entry):
        path = Path(entry["path"])
        key = self.music_entry_key(path)
        metadata = self.music_library_metadata.get(key, {})
        title = metadata.get("title") or entry["title"]
        details = []
        if metadata.get("artist"):
            details.append(metadata["artist"])
        if metadata.get("album"):
            details.append(metadata["album"])
        duration_ms = metadata.get("duration_ms")
        if duration_ms:
            seconds = duration_ms // 1000
            details.append(f"{seconds // 60}:{seconds % 60:02d}")
        details.append(entry["extension"])
        details.append(services.format_size(entry["size"]))
        if key in self.music_metadata_pending and not metadata.get("artist"):
            details.append("Reading tags…")
        return f"{title}\n{' · '.join(details)}"

    def music_entry_matches_search(self, entry, query):
        path = Path(entry["path"])
        metadata = self.music_library_metadata.get(
            self.music_entry_key(path),
            {},
        )
        selected_genre = (
            self.music_genre_combo.currentText()
            if hasattr(self, "music_genre_combo")
            else "All genres"
        )
        genre = str(metadata.get("genre") or "Unknown genre")
        if (
            selected_genre
            and selected_genre != "All genres"
            and genre.casefold() != selected_genre.casefold()
        ):
            return False
        if not query:
            return True
        searchable = " ".join(
            str(value or "")
            for value in (
                metadata.get("title") or entry["title"],
                metadata.get("artist"),
                metadata.get("album"),
                metadata.get("genre"),
                metadata.get("year"),
                path.name,
            )
        )
        return query in searchable.casefold()

    def build_music_library_track_row(self, entry):
        path = Path(entry["path"])
        metadata = self.music_library_metadata.get(
            self.music_entry_key(path),
            {},
        )
        values = (
            (metadata.get("title") or entry["title"], 3, "musicTrackTitle"),
            (metadata.get("artist") or "Unknown artist", 2, "musicTrackCell"),
            (metadata.get("album") or "Unknown album", 2, "musicTrackCell"),
            (metadata.get("year") or "—", 1, "musicTrackCell"),
            (metadata.get("genre") or "Unknown genre", 2, "musicTrackCell"),
            (
                HomeWindow.format_time(
                    (metadata.get("duration_ms") or 0) / 1000
                )
                if metadata.get("duration_ms")
                else "—",
                1,
                "musicTrackCell",
            ),
        )
        row_widget = self.build_music_track_row(
            values,
            lambda _checked=False, track=entry:
            self.play_music_library_entry(track),
            f"Play {metadata.get('title') or entry['title']}",
            True,
            lambda checked, track_path=str(path):
            self.set_music_path_checked(track_path, checked),
            str(path) in self.music_checked_paths,
            selection_hover_only=True,
            playing=self.music_library_entry_is_playing(entry),
        )
        return row_widget

    def music_library_entry_is_playing(self, entry):
        return self.music_track_item_is_playing(
            {"local_path": str(entry["path"])}
        )

    def music_track_item_is_playing(self, item):
        if self.current_video_item is None:
            return False
        current_path = self.local_audio_path(self.current_video_item)
        item_path = self.local_audio_path(item)
        return (
            current_path is not None
            and item_path is not None
            and self.music_entry_key(current_path)
            == self.music_entry_key(item_path)
        )

    def update_music_track_row_playing_state(
        self,
        row_widget,
        is_playing,
        icon_color,
    ):
        if row_widget.property("playing") != is_playing:
            row_widget.setProperty("playing", is_playing)
            row_widget.style().unpolish(row_widget)
            row_widget.style().polish(row_widget)
        play_button = row_widget.findChild(
            MusicTrackPlayButton,
            "musicTrackPlayButton",
        )
        if play_button is not None:
            play_button.set_active_playing(is_playing)
        indicator = row_widget.findChild(
            QWidget,
            "musicTrackPlayingIndicator",
        )
        if indicator is None:
            return
        indicator.setVisible(is_playing)
        file_icon = indicator.findChild(
            QLabel,
            "musicTrackPlayingFile",
        )
        note = indicator.findChild(
            QLabel,
            "musicTrackPlayingNote",
        )
        if file_icon is not None:
            file_icon.setPixmap(
                create_audio_file_icon(14, icon_color)
            )
        if note is not None:
            note.setPixmap(create_music_note_icon(14, icon_color))
        indicator.setAccessibleName("Now playing" if is_playing else "")
        row_widget.update_selection_checkbox()
        row_widget.update()

    def update_music_track_playing_state(self):
        colors = self.theme_colors()
        icon_color = (
            "#78C7FF"
            if QColor(colors["window"]).lightness() < 128
            else "#17618E"
        )
        current_path = (
            self.local_audio_path(self.current_video_item)
            if self.current_video_item is not None
            else None
        )
        current_key = (
            self.music_entry_key(current_path)
            if current_path is not None
            else None
        )
        if hasattr(self, "music_list_items"):
            for key, item in self.music_list_items.items():
                row_widget = self.music_library_list.itemWidget(item)
                if row_widget is not None:
                    self.update_music_track_row_playing_state(
                        row_widget,
                        key == current_key,
                        icon_color,
                    )
        if hasattr(self, "playlist_track_list"):
            playlist = self.playlists.get(self.current_playlist_name, [])
            for index in range(self.playlist_track_list.count()):
                item = self.playlist_track_list.item(index)
                row_widget = self.playlist_track_list.itemWidget(item)
                entry_index = item.data(Qt.ItemDataRole.UserRole)
                if (
                    row_widget is not None
                    and isinstance(playlist, list)
                    and isinstance(entry_index, int)
                    and 0 <= entry_index < len(playlist)
                ):
                    resolved = self.resolve_playlist_item(
                        playlist[entry_index]
                    )
                    self.update_music_track_row_playing_state(
                        row_widget,
                        self.music_track_item_is_playing(resolved),
                        icon_color,
                    )
        if hasattr(self, "music_album_detail_tracks"):
            for index in range(self.music_album_detail_tracks.count()):
                item = self.music_album_detail_tracks.item(index)
                row_widget = self.music_album_detail_tracks.itemWidget(item)
                if row_widget is not None:
                    self.update_music_track_row_playing_state(
                        row_widget,
                        self.music_track_item_is_playing(
                            {"local_path": item.data(
                                Qt.ItemDataRole.UserRole
                            )}
                        ),
                        icon_color,
                    )

    def build_music_track_row(
        self,
        values,
        play_callback,
        play_tooltip,
        play_enabled=True,
        selection_callback=None,
        selected=False,
        selection_hover_only=False,
        drag_list=None,
        drag_item=None,
        playing=False,
    ):
        row_widget = MusicTrackRowWidget()
        row_widget.setObjectName("musicTrackRow")
        row_widget.setProperty("playing", bool(playing))
        row_widget.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground,
            True,
        )
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(8, 3, 8, 3)
        row.setSpacing(8)

        if selection_callback is not None:
            select_box = SelectionCheckBox()
            select_box.setObjectName("musicTrackSelectionCheckbox")
            select_box.setFixedSize(24, 24)
            select_box.setAccessibleName("Select track")
            select_box.setToolTip("Select track")
            select_box.setProperty(
                "hideUntilRowHovered",
                selection_hover_only,
            )
            size_policy = select_box.sizePolicy()
            size_policy.setRetainSizeWhenHidden(True)
            select_box.setSizePolicy(size_policy)
            select_box.setChecked(selected)
            select_box.setVisible(not selection_hover_only or selected)
            select_box.toggled.connect(selection_callback)
            select_box.toggled.connect(
                lambda _checked, target=row_widget:
                target.update_selection_checkbox()
            )
            row.addWidget(select_box)

        play_button = MusicTrackPlayButton()
        play_button.setObjectName("musicTrackPlayButton")
        play_button.setFixedSize(40, 40)
        play_button.setToolTip(play_tooltip)
        play_button.setEnabled(play_enabled)
        play_button.clicked.connect(play_callback)
        row.addWidget(play_button)

        playing_indicator = QWidget()
        playing_indicator.setObjectName("musicTrackPlayingIndicator")
        playing_indicator.setFixedWidth(32)
        indicator_size_policy = playing_indicator.sizePolicy()
        indicator_size_policy.setRetainSizeWhenHidden(True)
        playing_indicator.setSizePolicy(indicator_size_policy)
        indicator_layout = QHBoxLayout(playing_indicator)
        indicator_layout.setContentsMargins(0, 0, 0, 0)
        indicator_layout.setSpacing(4)
        for object_name in (
            "musicTrackPlayingFile",
            "musicTrackPlayingNote",
        ):
            icon = QLabel()
            icon.setObjectName(object_name)
            icon.setFixedSize(14, 14)
            indicator_layout.addWidget(icon)
        playing_indicator.setVisible(bool(playing))
        row.addWidget(playing_indicator)

        for text, stretch, object_name in values:
            cell = ElidedLabel(str(text))
            cell.setObjectName(object_name)
            cell.setToolTip(str(text))
            row.addWidget(cell, stretch)
        if drag_list is not None and drag_item is not None:
            drag_filter = PlaylistTrackDragFilter(
                drag_list,
                drag_item,
                row_widget,
            )
            row_widget.installEventFilter(drag_filter)
            for cell in row_widget.findChildren(ElidedLabel):
                cell.installEventFilter(drag_filter)
        row_widget.update_selection_checkbox()
        return row_widget

    def set_music_path_checked(self, path, checked):
        if checked:
            self.music_checked_paths.add(path)
        else:
            self.music_checked_paths.discard(path)
        self.update_music_selection_toolbar()

    def music_library_render_key(self):
        return (
            self.music_library_data_revision,
            self.music_search_input.text().strip().casefold(),
            self.music_genre_combo.currentText(),
            self.music_sort_combo.currentText(),
            self.music_group_combo.currentText(),
            self.music_artist_filter.casefold(),
        )

    def show_cached_music_library_items(self):
        query = self.music_search_input.text().strip()
        has_entries = bool(self.music_list_items)
        self.music_library_list.setVisible(has_entries)
        self.music_library_header_row.hide()
        self.music_library_empty_label.setVisible(not has_entries)
        self.music_library_empty_label.setText(
            "No local music found.\nAdd music folders in Settings, then refresh."
            if not query
            else "No tracks match your search."
        )
        total = len(self.music_library_entries)
        visible = len(self.music_list_items)
        if query or self.music_genre_combo.currentText() != "All genres":
            self.music_library_count_label.setText(
                f"{visible} of {total} songs"
            )
        else:
            self.music_library_count_label.setText(
                f"{total} song" if total == 1 else f"{total} songs"
            )
        self.set_music_library_loading(False)
        self.update_music_selection_toolbar()

    def render_music_library_items(self, _value=None):
        if not hasattr(self, "music_library_list"):
            return
        if self.music_library_scan_in_progress or self.music_metadata_pending:
            return
        self.refresh_music_genre_options()
        group_mode = self.music_group_combo.currentText()
        active_tab = {
            "No grouping": "Songs",
            "Album": "Albums",
            "Artist": "Artists",
        }.get(group_mode)
        album_filter = getattr(self, "music_album_filter", "")
        artist_filter = getattr(self, "music_artist_filter", "")
        if album_filter:
            active_tab = "Albums"
        elif getattr(self, "music_album_view", False):
            active_tab = "Albums"
        elif artist_filter or getattr(self, "music_artist_view", False):
            active_tab = "Artists"
        if active_tab is not None:
            for label, button in self.music_library_tabs.items():
                button.setChecked(label == active_tab)
        if album_filter:
            self.set_music_album_detail_mode(True)
            self.render_music_album_detail()
            return
        self.set_music_album_detail_mode(False)
        if active_tab == "Albums" and not album_filter:
            self.music_library_list.hide()
            self.music_artist_scroll.hide()
            self.music_album_grid.show()
            self.render_music_album_grid()
            return
        if (
            active_tab == "Artists"
            and getattr(self, "music_artist_view", False)
            and not artist_filter
        ):
            self.music_library_list.hide()
            self.music_album_grid.hide()
            self.music_artist_scroll.show()
            self.render_music_artist_grid()
            return
        self.music_artist_scroll.hide()
        self.music_album_grid.hide()
        self.music_library_list.show()
        selected_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.music_library_list.selectedItems()
        }
        query = self.music_search_input.text().strip().casefold()
        entries = [
            entry
            for entry in self.music_library_entries
            if self.music_entry_matches_search(entry, query)
        ]
        if artist_filter:
            entries = [
                entry for entry in entries
                if self.music_artist_name_for_entry(entry).casefold()
                == artist_filter.casefold()
            ]
        sort_mode = self.music_sort_combo.currentText()

        def sort_key(entry):
            path = Path(entry["path"])
            metadata = self.music_library_metadata.get(
                self.music_entry_key(path),
                {},
            )
            title = str(metadata.get("title") or entry["title"]).casefold()
            if sort_mode == "Artist":
                return (
                    str(metadata.get("artist") or "Unknown artist").casefold(),
                    title,
                    path.name.casefold(),
                )
            if sort_mode == "Recently added":
                return (entry["mtime_ns"], path.name.casefold())
            return (title, path.name.casefold())

        entries.sort(
            key=sort_key,
            reverse=sort_mode in ("Z–A", "Recently added"),
        )
        if group_mode != "No grouping":
            entries.sort(
                key=lambda entry: (
                    str(
                        self.music_library_metadata.get(
                            self.music_entry_key(entry["path"]),
                            {},
                        ).get(group_mode.casefold())
                        or f"Unknown {group_mode.casefold()}"
                    ).casefold(),
                    sort_key(entry),
                )
            )
        self.music_library_render_generation += 1
        generation = self.music_library_render_generation
        self.music_library_list.setUpdatesEnabled(False)
        self.music_library_list.clear()
        self.music_list_items = {}
        self.set_music_library_loading(
            True,
            f"Preparing {len(entries)} songs…",
        )
        self.music_library_render_state = {
            "entries": entries,
            "group_mode": group_mode,
            "query": query,
            "selected_paths": selected_paths,
            "current_group": None,
            "index": 0,
            "render_key": self.music_library_render_key(),
        }
        self.render_music_library_items_batch(generation)

    def render_music_library_items_batch(self, generation):
        state = self.music_library_render_state
        if generation != self.music_library_render_generation or state is None:
            return
        entries = state["entries"]
        end = min(
            state["index"] + MUSIC_LIBRARY_RENDER_BATCH_SIZE,
            len(entries),
        )
        for entry in entries[state["index"]:end]:
            path = str(entry["path"])
            metadata = self.music_library_metadata.get(
                self.music_entry_key(path), {}
            )
            group_mode = state["group_mode"]
            if group_mode != "No grouping":
                group = str(
                    metadata.get(group_mode.casefold())
                    or f"Unknown {group_mode.casefold()}"
                )
            else:
                first_character = str(
                    metadata.get("title") or entry["title"]
                ).strip()[:1]
                group = (
                    first_character.upper()
                    if first_character.isalpha()
                    else "#" if first_character.isdigit()
                    else "&"
                )
            if group != state["current_group"]:
                heading = QListWidgetItem(group)
                heading.setFlags(Qt.ItemFlag.ItemIsEnabled)
                heading.setData(
                    Qt.ItemDataRole.UserRole + 1,
                    "group_heading",
                )
                heading.setForeground(
                    QColor(self.theme_colors()["accent"])
                )
                heading.setSizeHint(QSize(100, 32))
                self.music_library_list.addItem(heading)
                state["current_group"] = group
            accessible_text = self.music_entry_text(entry)
            item = QListWidgetItem("")
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                accessible_text,
            )
            item.setToolTip(path)
            item.setSizeHint(QSize(100, 48))
            self.music_library_list.addItem(item)
            self.music_library_list.setItemWidget(
                item,
                self.build_music_library_track_row(entry),
            )
            self.music_list_items[self.music_entry_key(path)] = item
            if path in state["selected_paths"]:
                item.setSelected(True)
        state["index"] = end
        if end < len(entries):
            self.music_library_loading_label.setText(
                f"Preparing songs: {end} of {len(entries)}…"
            )
            QTimer.singleShot(
                0,
                lambda active_generation=generation:
                self.render_music_library_items_batch(active_generation),
            )
            return
        self.finish_music_library_render(generation)

    def finish_music_library_render(self, generation):
        state = self.music_library_render_state
        if generation != self.music_library_render_generation or state is None:
            return
        entries = state["entries"]
        query = state["query"]
        total = len(self.music_library_entries)
        visible = len(entries)
        if query:
            self.music_library_count_label.setText(
                f"{visible} of {total} songs"
            )
        elif self.music_genre_combo.currentText() != "All genres":
            self.music_library_count_label.setText(
                f"{visible} of {total} songs"
            )
        else:
            self.music_library_count_label.setText(
                f"{total} song" if total == 1 else f"{total} songs"
            )
        self.music_library_list.setUpdatesEnabled(True)
        has_entries = bool(entries)
        self.music_library_list.setVisible(has_entries)
        self.music_library_header_row.hide()
        self.music_library_empty_label.setVisible(not has_entries)
        self.music_library_empty_label.setText(
            "No local music found.\nAdd music folders in Settings, then refresh."
            if not query
            else "No tracks match your search."
        )
        self.set_music_library_loading(False)
        self.music_library_refresh_button.setEnabled(True)
        self.music_shuffle_button.setEnabled(bool(entries))
        self.update_music_selection_toolbar()
        self.update_music_track_playing_state()
        self.music_library_rendered_key = state.get("render_key")
        self.music_library_render_state = None
        if self.music_library_refresh_after_cached_render:
            self.music_library_refresh_after_cached_render = False
            QTimer.singleShot(0, self.refresh_music_library)

    def music_metadata_loaded(self, request_id, media_path, metadata):
        key = self.music_entry_key(media_path)
        signals = self.music_metadata_signals.pop((request_id, key), None)
        if signals is not None:
            signals.deleteLater()
        if request_id != self.music_library_scan_id:
            return
        self.music_metadata_pending.discard(key)
        entry = next(
            (
                item for item in self.music_library_entries
                if self.music_entry_key(item["path"]) == key
            ),
            None,
        )
        if entry is not None and (
            metadata.get("mtime_ns") != entry["mtime_ns"]
            or metadata.get("size") != entry["size"]
        ):
            metadata = None
        if entry is not None and metadata is not None:
            self.music_library_metadata[key] = metadata
            self.music_library_data_revision += 1
        if self.music_metadata_pending:
            completed = (
                self.music_metadata_total - len(self.music_metadata_pending)
            )
            self.music_library_loading_label.setText(
                f"Reading details for {completed} of "
                f"{self.music_metadata_total} songs…"
            )
        else:
            self.save_music_library_cache()
            self.render_music_library_items()

    def music_item_for_entry(self, entry):
        path = Path(entry["path"])
        metadata = self.music_library_metadata.get(
            self.music_entry_key(path),
            {},
        )
        item = {
            "local_path": str(path),
            "source": "Music Library",
            "title": metadata.get("title") or entry["title"],
        }
        for key in ("artist", "album", "year", "genre", "duration_ms"):
            if metadata.get(key) is not None:
                item[key] = metadata[key]
        return item

    def selected_music_entries(self):
        selected_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.music_library_list.selectedItems()
        } | self.music_checked_paths
        return [
            entry
            for entry in self.music_library_entries
            if str(entry["path"]) in selected_paths
            and self.music_entry_matches_search(
                entry,
                self.music_search_input.text().strip().casefold(),
            )
        ]

    def select_all_visible_music(self, checked):
        for item in self.music_list_items.values():
            row = self.music_library_list.itemWidget(item)
            checkbox = (
                row.findChild(QCheckBox, "musicTrackSelectionCheckbox")
                if row is not None
                else None
            )
            if checkbox is not None:
                checkbox.setChecked(checked)
            if not checked:
                item.setSelected(False)
        self.update_music_selection_toolbar()

    def clear_music_selection(self):
        self.music_checked_paths.clear()
        self.music_library_list.clearSelection()
        for item in self.music_list_items.values():
            row = self.music_library_list.itemWidget(item)
            checkbox = (
                row.findChild(QCheckBox, "musicTrackSelectionCheckbox")
                if row is not None
                else None
            )
            if checkbox is not None:
                was_blocked = checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(was_blocked)
                row.update_selection_checkbox()
        self.update_music_selection_toolbar()

    def update_music_selection_toolbar(self):
        if not hasattr(self, "music_library_list"):
            return
        selected_count = len(self.selected_music_entries())
        self.music_selection_count_label.setText(
            f"{selected_count} item"
            f"{'s' if selected_count != 1 else ''} selected"
        )
        visible_items = list(self.music_list_items.values())
        visible_selected = sum(
            item.isSelected()
            or str(item.data(Qt.ItemDataRole.UserRole))
            in self.music_checked_paths
            for item in visible_items
        )
        select_all = self.music_select_all_checkbox
        was_blocked = select_all.blockSignals(True)
        select_all.setChecked(
            bool(visible_items) and visible_selected == len(visible_items)
        )
        select_all.blockSignals(was_blocked)
        self.music_selection_toolbar.setVisible(selected_count > 0)
        self.music_clear_selection_button.setEnabled(selected_count > 0)
        self.music_play_selected_button.setEnabled(selected_count > 0)
        self.music_queue_next_button.setEnabled(selected_count > 0)
        self.music_add_playlist_button.setEnabled(selected_count > 0)

    def play_queue_selected_indices(self):
        selected = []
        for index in range(self.play_queue_list.count()):
            item = self.play_queue_list.item(index)
            row = self.play_queue_list.itemWidget(item)
            checkbox = (
                row.findChild(QCheckBox, "playQueueSelectionCheckbox")
                if row is not None
                else None
            )
            if checkbox is not None and checkbox.isChecked():
                selected.append(index)
        return selected

    def select_all_play_queue_items(self, checked):
        for index in range(self.play_queue_list.count()):
            row = self.play_queue_list.itemWidget(
                self.play_queue_list.item(index)
            )
            checkbox = (
                row.findChild(QCheckBox, "playQueueSelectionCheckbox")
                if row is not None
                else None
            )
            if checkbox is not None:
                was_blocked = checkbox.blockSignals(True)
                checkbox.setChecked(checked)
                checkbox.blockSignals(was_blocked)
        self.update_play_queue_selection_toolbar()

    def clear_play_queue_selection(self):
        self.select_all_play_queue_items(False)

    def update_play_queue_selection_toolbar(self):
        if not hasattr(self, "play_queue_list"):
            return
        selected_count = len(self.play_queue_selected_indices())
        total_count = self.play_queue_list.count()
        self.play_queue_selection_count.setText(
            f"{selected_count} item"
            f"{'s' if selected_count != 1 else ''} selected"
        )
        select_all = self.play_queue_select_all_checkbox
        was_blocked = select_all.blockSignals(True)
        select_all.setChecked(
            total_count > 0 and selected_count == total_count
        )
        select_all.blockSignals(was_blocked)
        self.play_queue_selection_toolbar.setVisible(selected_count > 0)
        self.play_queue_clear_selection_button.setEnabled(selected_count > 0)
        self.play_queue_remove_selected_button.setEnabled(selected_count > 0)

    def remove_selected_play_queue_items(self):
        indices = self.play_queue_selected_indices()
        if not indices:
            return
        for index in sorted(indices, reverse=True):
            self.remove_from_play_queue(index)
        self.show_confirmation_toast(
            f"Removed {len(indices)} item(s) from the play queue."
        )

    def play_music_library_item_from_row(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        entry = next(
            (
                item for item in self.music_library_entries
                if str(item["path"]) == str(path)
            ),
            None,
        )
        if entry is not None:
            self.play_music_library_entry(entry)

    def play_music_library_entry(self, entry):
        self.play_home_item(self.music_item_for_entry(entry))

    def play_selected_music(self):
        entries = self.selected_music_entries()
        if not entries:
            return
        self.playback_items = [
            self.music_item_for_entry(entry) for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def shuffle_music_library(self):
        entries = [
            entry
            for entry in self.music_library_entries
            if self.music_entry_matches_search(
                entry,
                self.music_search_input.text().strip().casefold(),
            )
        ]
        if not entries:
            self.music_library_status_label.setText(
                "No music is available to shuffle."
            )
            return
        random.shuffle(entries)
        self.playback_items = [
            self.music_item_for_entry(entry) for entry in entries
        ]
        self.playback_index = -1
        self.play_queue_item(0)

    def queue_selected_music_next(self):
        self.queue_music_entries_next(self.selected_music_entries())

    def queue_music_entries_next(self, entries):
        items = [self.music_item_for_entry(entry) for entry in entries]
        if not items:
            return
        existing = {self.queue_item_key(item) for item in self.playback_items}
        additions = []
        for item in items:
            key = self.queue_item_key(item)
            if key not in existing:
                additions.append(item)
                existing.add(key)
        if not additions:
            self.music_library_status_label.setText(
                "Those songs are already in the play queue."
            )
            return
        insert_at = max(0, self.playback_index + 1)
        self.playback_items[insert_at:insert_at] = additions
        self.refresh_play_queue()
        self.show_confirmation_toast(
            f"Added {len(additions)} song(s) to play next."
        )

    def add_music_selection_to_playlist(self):
        self.add_music_entries_to_playlist(self.selected_music_entries())

    def add_music_entries_to_playlist(self, entries):
        entries = list(entries)
        if not entries:
            return
        new_playlist_label = "+ New playlist..."
        choices = [*self.playlists, new_playlist_label]
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Add music to playlist")
        dialog.setLabelText("Choose a playlist:")
        dialog.setComboBoxItems(choices)
        dialog.setComboBoxEditable(False)
        dialog.setMinimumSize(QSize(400, 220))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dialog.textValue()
        if selected == new_playlist_label:
            name, name_accepted = QInputDialog.getText(
                self, "New playlist", "Playlist name:"
            )
            if not name_accepted or not self.create_playlist(name):
                return
            selected = name.strip()
        added = self.add_playlist_items(
            selected,
            [self.music_item_for_entry(entry) for entry in entries],
        )
        if not added:
            message = (
                self.playlist_detail_status.text()
                or "Couldn't add those songs to the playlist."
            )
            if self.music_album_filter:
                self.show_confirmation_toast(message)
            else:
                self.music_library_status_label.setText(message)

    def show_music_library_context_menu(self, position):
        item = self.music_library_list.itemAt(position)
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        selected_paths = {
            str(selected.data(Qt.ItemDataRole.UserRole))
            for selected in self.music_library_list.selectedItems()
        }
        selected_entries = (
            self.selected_music_entries()
            if str(path) in selected_paths
            else []
        )
        entry = next(
            (
                candidate for candidate in self.music_library_entries
                if str(candidate["path"]) == str(path)
            ),
            None,
        )
        if entry is None:
            return
        entries = selected_entries or [entry]
        menu = QMenu(self)
        play_action = menu.addAction(
            "Play selected" if len(entries) > 1 else "Play now"
        )
        queue_action = menu.addAction("Play next")
        playlist_action = menu.addAction("Add to playlist")
        folder_action = menu.addAction("Open file location")
        selected_action = menu.exec(
            self.music_library_list.viewport().mapToGlobal(position)
        )
        if selected_action == play_action:
            if len(entries) > 1:
                self.playback_items = [
                    self.music_item_for_entry(value) for value in entries
                ]
                self.playback_index = -1
                self.play_queue_item(0)
            else:
                self.play_home_item(self.music_item_for_entry(entry))
        elif selected_action == queue_action:
            self.queue_music_entries_next(entries)
        elif selected_action == playlist_action:
            if len(entries) == 1:
                self.add_playlist_item_for_music(entry)
            else:
                self.add_music_selection_to_playlist()
        elif selected_action == folder_action:
            self.open_music_library_file_location(path)

    def add_playlist_item_for_music(self, entry):
        self.save_playlist_item(self.music_item_for_entry(entry))

    def open_music_library_file_location(self, media_path):
        path = Path(media_path)
        if not path.is_file():
            self.music_library_status_label.setText(
                "This audio file is no longer available."
            )
            return False
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            self.music_library_status_label.setText(
                "Couldn't open the audio file's folder."
            )
            return False
        return True

    def downloaded_media_loaded(self, request_id, entries, inaccessible):
        if request_id != self.downloaded_scan_id:
            return
        self.downloaded_refresh_button.setEnabled(True)
        self.downloaded_media_list.clear()
        for entry in entries:
            path = Path(entry["path"])
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setSizeHint(QSize(100, 72))
            self.downloaded_media_list.addItem(item)

            row = QFrame()
            row.setObjectName("mediaRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(12, 8, 10, 8)
            details = QVBoxLayout()
            title = QLabel(entry["title"])
            title.setStyleSheet("font-weight: 700;")
            details.addWidget(title)
            metadata = QLabel(
                f"{'Audio' if path.suffix.lower() in services.AUDIO_FILE_EXTENSIONS else 'Video'}"
                f" · {entry['extension']} · {services.format_size(entry['size'])}"
            )
            metadata.setObjectName("muted")
            details.addWidget(metadata)
            row_layout.addLayout(details, 1)
            play_button = QPushButton("Play")
            play_button.clicked.connect(
                lambda _checked=False, media_path=path:
                self.play_downloaded_media(media_path)
            )
            row_layout.addWidget(play_button)
            queue_button = QPushButton("Queue")
            queue_button.clicked.connect(
                lambda _checked=False, media_path=path:
                self.enqueue_home_item({
                    "local_path": str(media_path),
                    "source": "Downloaded",
                    "title": media_path.stem,
                })
            )
            row_layout.addWidget(queue_button)
            playlist_button = QPushButton("Add to playlist")
            playlist_button.setToolTip("Add this download to a playlist")
            playlist_button.clicked.connect(
                lambda _checked=False, media_path=path:
                self.save_playlist_item({
                    "local_path": str(media_path),
                    "source": "Downloaded",
                    "title": media_path.stem,
                })
            )
            row_layout.addWidget(playlist_button)
            self.downloaded_media_list.setItemWidget(item, row)

        count = len(entries)
        self.downloaded_count_label.setText(
            f"{count} item" if count == 1 else f"{count} items"
        )
        if inaccessible:
            self.downloaded_status_label.setText(
                f"{inaccessible} file or folder entries couldn't be read."
            )
            self.downloaded_status_label.show()
        else:
            self.downloaded_status_label.clear()
            self.downloaded_status_label.hide()

    def downloaded_media_failed(self, request_id, message):
        if request_id != self.downloaded_scan_id:
            return
        self.downloaded_refresh_button.setEnabled(True)
        self.downloaded_status_label.setText(
            f"Couldn't scan downloaded media: {message}"
        )
        self.downloaded_status_label.show()

    def play_downloaded_item(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            self.play_downloaded_media(path)

    def play_downloaded_media(self, media_path):
        path = Path(media_path)
        if not path.is_file():
            self.downloaded_status_label.setText(
                "This downloaded file is no longer available."
            )
            self.refresh_downloaded_media()
            return
        self.play_home_item({
            "local_path": str(path),
            "source": "Downloaded",
            "title": path.stem,
        })

    def refresh_play_queue(self):
        if not hasattr(self, "play_queue_list"):
            return
        self.play_queue_list.clear()
        item_count = len(self.playback_items)
        self.play_queue_count_label.setText(
            f"{item_count} item" if item_count == 1 else f"{item_count} items"
        )
        self.play_queue_play_all_button.setEnabled(bool(item_count))
        self.play_queue_clear_button.setEnabled(bool(item_count))
        if hasattr(self, "previous_button"):
            self.previous_button.setEnabled(item_count > 0)
            self.next_button.setEnabled(item_count > 0)
            self.shuffle_button.setEnabled(True)
            self.repeat_button.setEnabled(True)
            self.fullscreen_button.setEnabled(True)
        self.update_windows_taskbar_thumbnail_toolbar()
        self.play_queue_list.setVisible(bool(item_count))
        self.play_queue_empty_state.setVisible(not item_count)
        if not item_count:
            self.update_play_queue_selection_toolbar()
            return

        for index, media in enumerate(self.playback_items):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setSizeHint(QSize(100, 72))
            self.play_queue_list.addItem(item)

            row = MusicTrackRowWidget()
            is_current = (
                index == self.playback_index
                and (
                    self.restored_music_pending
                    or (
                        self.current_video_item is not None
                        and self.queue_item_key(media)
                        == self.queue_item_key(self.current_video_item)
                    )
                )
            )
            row.setObjectName(
                "playQueueCurrentRow" if is_current else "mediaRow"
            )
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(12, 8, 10, 8)
            select_box = SelectionCheckBox()
            select_box.setObjectName("playQueueSelectionCheckbox")
            select_box.setFixedSize(24, 24)
            select_box.setAccessibleName(
                f"Select {self.playback_item_title(media)}"
            )
            select_box.setToolTip("Select queued item")
            select_box.setProperty("hideUntilRowHovered", True)
            size_policy = select_box.sizePolicy()
            size_policy.setRetainSizeWhenHidden(True)
            select_box.setSizePolicy(size_policy)
            select_box.setVisible(False)
            select_box.toggled.connect(
                lambda _checked:
                self.update_play_queue_selection_toolbar()
            )
            select_box.toggled.connect(
                lambda _checked, target=row:
                target.update_selection_checkbox()
            )
            row_layout.addWidget(select_box)
            number = QLabel(f"{index + 1:02d}")
            number.setObjectName("queueTrackNumber")
            number.setFixedWidth(34)
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row_layout.addWidget(number)
            details = QVBoxLayout()
            title = QLabel(self.playback_item_title(media))
            title.setObjectName("playQueueItemTitle")
            title.setMinimumWidth(0)
            title.setSizePolicy(
                QSizePolicy.Policy.Ignored,
                QSizePolicy.Policy.Preferred,
            )
            title.setToolTip(title.text())
            details.addWidget(title)
            if is_current:
                subtitle = (
                    "Ready to resume"
                    if self.restored_music_pending
                    else "Now playing"
                )
            elif isinstance(media, dict):
                subtitle = media.get("source") or "Online media"
            else:
                subtitle = "Downloaded media"
            source = QLabel(subtitle)
            source.setObjectName("muted")
            details.addWidget(source)
            row_layout.addLayout(details, 1)

            play_button = QPushButton("▶")
            play_button.setObjectName("playQueueItemPlayButton")
            play_button.setFixedSize(38, 32)
            play_button.setAccessibleName("Play queued item")
            play_button.setToolTip("Play this queued item")
            play_button.clicked.connect(
                lambda _checked=False, selected=index:
                self.play_queue_item(selected)
            )
            row_layout.addWidget(play_button)
            remove_button = QPushButton("Remove")
            remove_button.clicked.connect(
                lambda _checked=False, selected=index:
                self.remove_from_play_queue(selected)
            )
            row_layout.addWidget(remove_button)
            self.play_queue_list.setItemWidget(item, row)
            item.setSizeHint(row.sizeHint().expandedTo(QSize(100, 72)))
        self.update_play_queue_selection_toolbar()

    def play_queue_item_from_row(self, item):
        index = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(index, int):
            self.play_queue_item(index)

    def play_queue_item(self, index):
        if index < 0 or index >= len(self.playback_items):
            return
        self.restored_music_pending = False
        self.playback_index = index
        item = self.playback_items[index]
        self.play_queue_status_label.setText(
            f"Now playing: {self.playback_item_title(item)}."
        )
        if isinstance(item, dict):
            playback_item = item
        else:
            path = Path(item)
            playback_item = {
                "local_path": str(path),
                "source": "Downloaded",
                "title": path.stem,
            }
        self.play_video_item(playback_item)
        if (
            self.current_page_name == "Video Library"
            and self.local_audio_path(playback_item) is None
        ):
            self.show_player_page()
        self.refresh_play_queue()

    def play_next_queue_item(self):
        if not self.playback_items:
            return False
        if self.repeat_mode == "one" and self.playback_index >= 0:
            next_index = self.playback_index
        elif self.shuffle_enabled and len(self.playback_items) > 1:
            choices = [
                index for index in range(len(self.playback_items))
                if index != self.playback_index
            ]
            next_index = random.choice(choices)
        else:
            next_index = self.playback_index + 1 if self.playback_index >= 0 else 0
            if next_index >= len(self.playback_items):
                if self.repeat_mode != "all":
                    return False
                next_index = 0
        self.play_queue_item(next_index)
        return True

    def previous_track(self):
        if self.current_video_item is not None:
            if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
                current = (
                    self.seek_slider.value()
                    / 1000
                    * self.current_duration_seconds
                )
                if current > 3:
                    return self.send_youtube_command("seek", seconds=0)
            elif self.vlc_player is not None:
                try:
                    if self.vlc_player.get_time() > 3000:
                        return self.vlc_player.set_time(0) != -1
                except (AttributeError, RuntimeError, TypeError) as error:
                    self.player_status.setText(
                        f"Couldn't restart the current media: {error}"
                    )
                    return False
        return self.move_track(-1)

    def next_track(self):
        return self.move_track(1)

    def move_track(self, direction):
        if not self.playback_items:
            self.player_status.setText("No other media is in the play queue.")
            return False
        if self.shuffle_enabled and direction > 0 and len(self.playback_items) > 1:
            choices = [
                index for index in range(len(self.playback_items))
                if index != self.playback_index
            ]
            target = random.choice(choices)
        else:
            target = self.playback_index + direction
            if self.repeat_mode == "all":
                target %= len(self.playback_items)
            elif target < 0 or target >= len(self.playback_items):
                return False
        self.play_queue_item(target)
        return True

    def update_player_transport_icons(self):
        colors = self.theme_colors()
        icon_color = self.player_control_icon_color()
        shuffle_color = (
            colors["accent"] if self.shuffle_enabled else icon_color
        )
        repeat_color = (
            colors["accent"]
            if self.repeat_mode != "off"
            else icon_color
        )
        self.shuffle_button.setIcon(
            QIcon(create_transport_icon("shuffle", 20, shuffle_color))
        )
        self.repeat_button.setIcon(
            QIcon(create_transport_icon(
                "repeat",
                20,
                repeat_color,
                repeat_one=self.repeat_mode == "one",
            ))
        )
        self.previous_button.setIcon(
            QIcon(create_transport_icon("previous", 20, icon_color))
        )
        self.next_button.setIcon(
            QIcon(create_transport_icon("next", 20, icon_color))
        )
        self.volume_button.setIcon(
            QIcon(create_volume_icon(
                self.volume_slider.value(),
                muted=self.volume_slider.value() == 0,
                color=icon_color,
            ))
        )
        self.fullscreen_button.setIcon(
            QIcon(create_frame_icon(
                "exit_fullscreen"
                if getattr(self, "immersive_player_active", False)
                else "fullscreen",
                color=icon_color,
            ))
        )
        self.picture_in_picture_button.setIcon(
            QIcon(create_frame_icon("pip", color=icon_color))
        )
        self.player_more_button.setIcon(
            QIcon(create_frame_icon("more", color=icon_color))
        )

    def player_control_icon_color(self):
        if getattr(self, "immersive_player_active", False):
            return "#f4f5f7"
        return self.theme_colors()["text"]

    def toggle_shuffle(self, enabled=None):
        self.shuffle_enabled = (
            not self.shuffle_enabled if enabled is None else bool(enabled)
        )
        self.shuffle_button.blockSignals(True)
        self.shuffle_button.setChecked(self.shuffle_enabled)
        self.shuffle_button.blockSignals(False)
        self.shuffle_button.setToolTip(
            "Shuffle is on" if self.shuffle_enabled else "Shuffle is off"
        )
        self.update_player_transport_icons()
        return self.shuffle_enabled

    def set_player_play_state(self, state):
        icons = {
            "Play": "▶",
            "Pause": "Ⅱ",
            "Resume": "▶",
            "Replay": "▶",
        }
        icon = icons.get(state, "▶")
        self.play_button.setText(icon)
        self.play_button.setAccessibleName(state)
        self.play_button.setToolTip(state)
        self.update_windows_taskbar_thumbnail_toolbar()
        self.update_music_track_playing_state()

    def handle_windows_taskbar_button_created(self):
        self.windows_taskbar_ready = True
        self.initialize_windows_taskbar_thumbnail_toolbar()

    def initialize_windows_taskbar_thumbnail_toolbar(self):
        toolbar = self.windows_taskbar_thumbnail_toolbar
        if toolbar.init_attempted or not self.windows_taskbar_ready:
            return
        icons = {
            "previous": create_transport_icon(
                "previous", 24, "#FFFFFF"
            ),
            "play": create_transport_icon("play", 24, "#FFFFFF"),
            "pause": create_transport_icon("pause", 24, "#FFFFFF"),
            "next": create_transport_icon("next", 24, "#FFFFFF"),
        }
        try:
            initialized = toolbar.initialize(
                int(self.winId()),
                icons,
                self.play_button.accessibleName(),
                bool(self.playback_items),
            )
            if initialized:
                self.windows_taskbar_thumbnail_retries = 0
        except OSError:
            logging.warning(
                "Couldn't initialize Windows taskbar playback controls.",
                exc_info=True,
            )
            self.windows_taskbar_thumbnail_retries += 1
            if (
                self.windows_taskbar_ready
                and self.windows_taskbar_thumbnail_retries < 6
            ):
                QTimer.singleShot(
                    500,
                    self.initialize_windows_taskbar_thumbnail_toolbar,
                )

    def update_windows_taskbar_thumbnail_toolbar(self):
        toolbar = getattr(
            self,
            "windows_taskbar_thumbnail_toolbar",
            None,
        )
        if toolbar is None or not toolbar.initialized:
            return
        play_state = (
            self.play_button.accessibleName()
            if hasattr(self, "play_button")
            else "Play"
        )
        try:
            toolbar.update(play_state, bool(self.playback_items))
        except OSError:
            logging.warning(
                "Couldn't update Windows taskbar playback controls.",
                exc_info=True,
            )
            toolbar.close()

    def handle_windows_taskbar_thumbnail_button(self, button_id):
        if button_id == WindowsTaskbarThumbnailToolbar.PREVIOUS_BUTTON:
            self.previous_track()
        elif button_id == WindowsTaskbarThumbnailToolbar.NEXT_BUTTON:
            self.next_track()
        elif (
            button_id
            == WindowsTaskbarThumbnailToolbar.PLAY_PAUSE_BUTTON
        ):
            if self.current_video_item is None and self.playback_items:
                index = (
                    self.playback_index
                    if self.playback_index >= 0
                    else 0
                )
                self.play_queue_item(index)
            else:
                self.toggle_playback()

    def nativeEvent(self, event_type, message):
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            native_message = ctypes.cast(
                int(message),
                ctypes.POINTER(wintypes.MSG),
            ).contents
            if (
                native_message.message == 0x0111
                and (
                    (int(native_message.wParam) >> 16) & 0xFFFF
                )
                == 0x1800
            ):
                button_id = int(native_message.wParam) & 0xFFFF
                if button_id in (
                    WindowsTaskbarThumbnailToolbar.PREVIOUS_BUTTON,
                    WindowsTaskbarThumbnailToolbar.PLAY_PAUSE_BUTTON,
                    WindowsTaskbarThumbnailToolbar.NEXT_BUTTON,
                ):
                    self.handle_windows_taskbar_thumbnail_button(button_id)
                    return True, 0
        return super().nativeEvent(event_type, message)

    def set_fullscreen_button_state(self, fullscreen):
        label = "Exit fullscreen" if fullscreen else "Fullscreen"
        self.fullscreen_button.setText("")
        self.fullscreen_button.setIcon(
            QIcon(create_frame_icon(
                "exit_fullscreen" if fullscreen else "fullscreen",
                color=self.player_control_icon_color(),
            ))
        )
        self.fullscreen_button.setAccessibleName(label)
        self.fullscreen_button.setToolTip(label)
        self.seek_slider.setProperty("immersive", fullscreen)
        self.seek_slider.style().unpolish(self.seek_slider)
        self.seek_slider.style().polish(self.seek_slider)
        self.seek_slider.update()

    def toggle_volume_mute(self):
        current = self.volume_slider.value()
        if current:
            self.previous_volume_value = current
            self.volume_slider.setValue(0)
        else:
            self.volume_slider.setValue(
                max(1, getattr(self, "previous_volume_value", 70))
            )

    def toggle_repeat(self):
        self.repeat_mode = {
            "off": "all",
            "all": "one",
            "one": "off",
        }[self.repeat_mode]
        labels = {
            "off": "Repeat off",
            "all": "Repeat all",
            "one": "Repeat one",
        }
        self.repeat_button.setAccessibleName(labels[self.repeat_mode])
        self.repeat_button.setToolTip(labels[self.repeat_mode])
        self.update_player_transport_icons()
        return self.repeat_mode

    def remove_from_play_queue(self, index):
        if index < 0 or index >= len(self.playback_items):
            return
        if self.restored_music_pending and index == self.playback_index:
            self.restored_music_pending = False
            self.player_title.setText("Nothing playing")
            self.player_page_title.setText("")
            self.player_subtitle.clear()
            self.set_player_play_state("Play")
            self.play_button.setEnabled(False)
        removed_item = self.playback_items[index]
        del self.playback_items[index]
        if index == self.playback_index:
            playing_item = self.current_video_item
            if (
                playing_item is not None
                and self.queue_item_key(playing_item)
                == self.queue_item_key(removed_item)
            ):
                self.playback_index = index - 1
            else:
                self.playback_index = -1
        elif index < self.playback_index:
            self.playback_index -= 1
        self.refresh_play_queue()

    def clear_play_queue(self):
        self.playback_items.clear()
        self.playback_index = -1
        self.restored_music_pending = False
        self.refresh_play_queue()
        self.show_confirmation_toast("Play queue cleared.")

    def start_feed(self):
        self.request_id += 1
        self.offset = 0
        self.loading = False
        self.has_more = True
        self.page_retry_count = 0
        self.page_cursors.clear()
        self.seen_items.clear()
        self.requested_thumbnails.clear()
        self.requested_duration_items.clear()
        self.view.cancel_scroll_animation()
        self.model.clear()
        self.home_feed_stack.setCurrentWidget(self.home_feed_skeleton)
        self.view.verticalScrollBar().setValue(0)
        self.status.clear()
        self.status.hide()
        self.load_more()

    def load_more(self):
        if self.loading or not self.has_more:
            return
        self.loading = True
        if self.model.items:
            columns = max(
                1,
                min(
                    6,
                    self.view.viewport().width() // HOME_MIN_CARD_WIDTH,
                ),
            )
            self.model.set_loading_placeholder_count(columns)
        worker = HomeFeedWorker(
            self.request_id,
            self.offset,
            self.active_label,
            self.active_query,
            self.page_cursors,
        )
        worker.signals.loaded.connect(self.feed_loaded)
        self.thread_pool.start(worker)

    def feed_loaded(self, request_id, items, has_more, errors, page_cursors=None):
        if request_id != self.request_id:
            return
        self.loading = False
        self.model.set_loading_placeholder_count(0)
        unique_items = []
        for item in items:
            source = item.get("source") or ""
            identity = item.get("source_id") or item.get("id") or item.get("title")
            key = (source, str(identity))
            if key not in self.seen_items:
                self.seen_items.add(key)
                unique_items.append(item)
        for item in unique_items:
            if (
                item.get("source") != "Internet Archive"
                and item.get("duration_seconds") is None
                and item.get("duration") is None
            ):
                item["duration_label"] = "Duration unavailable"
        self.model.append_items(unique_items)
        retry_page = (
            bool(errors)
            and self.page_retry_count < HOME_PAGE_ERROR_RETRIES
        )
        if retry_page:
            self.page_retry_count += 1
        else:
            self.page_retry_count = 0
            self.offset += HOME_BATCH_SIZE
            for provider, cursor in (page_cursors or {}).items():
                if cursor:
                    self.page_cursors[provider] = cursor
                else:
                    self.page_cursors.pop(provider, None)
        self.has_more = bool(has_more or retry_page)
        if self.model.items and not unique_items and not retry_page:
            self.has_more = False
        self.load_visible_thumbnails(request_id)

        if errors and not self.model.items:
            self.status.clear()
            self.status.hide()
            self.show_home_empty_state(offline=True)
        elif not self.model.items and not self.has_more:
            self.status.clear()
            self.status.hide()
            self.show_home_empty_state(offline=False)
        else:
            self.home_feed_stack.setCurrentWidget(
                self.view if self.model.items else self.home_feed_skeleton
            )
            self.status.clear()
            self.status.hide()

        if retry_page:
            QTimer.singleShot(
                services.HOME_PREFETCH_DELAY_MS,
                lambda token=request_id: self.load_more()
                if token == self.request_id else None,
            )

    def load_visible_thumbnails(self, request_id=None):
        request_id = self.request_id if request_id is None else request_id
        if request_id != self.request_id:
            return
        grid_size = self.view.gridSize()
        row_height = max(1, grid_size.height())
        columns = max(1, self.view.viewport().width() // max(1, grid_size.width()))
        first_row = self.view.verticalScrollBar().value() // row_height
        visible_rows = (
            self.view.viewport().height() + row_height - 1
        ) // row_height
        start = first_row * columns
        end = min(
            len(self.model.items),
            (first_row + visible_rows + 2) * columns,
        )
        for item in self.model.items[start:end]:
            if (
                item.get("source") == "Internet Archive"
                and item.get("duration_seconds") is None
                and item.get("duration") is None
                and not item.get("duration_label")
            ):
                identity = str(item.get("source_id") or item.get("id") or "")
                if identity and identity not in self.requested_duration_items:
                    self.requested_duration_items.add(identity)
                    worker = ArchiveDurationWorker(request_id, item)
                    worker.signals.loaded.connect(self.archive_duration_loaded)
                    worker.signals.failed.connect(self.archive_duration_failed)
                    self.thread_pool.start(worker)

            url = item.get("thumbnail") or item.get("catalog_poster")
            if (
                not url
                or url in self.model.images
                or url in self.requested_thumbnails
            ):
                continue
            self.requested_thumbnails.add(url)
            worker = ThumbnailWorker(request_id, url)
            worker.signals.thumbnail_loaded.connect(self.thumbnail_loaded)
            self.thread_pool.start(worker)

    def archive_duration_loaded(self, request_id, identity, duration):
        if request_id == self.request_id:
            self.model.set_duration(identity, duration)

    def archive_duration_failed(self, request_id, identity, message):
        if request_id != self.request_id:
            return
        logging.warning(
            "Couldn't retrieve duration for Internet Archive item %s: %s",
            identity,
            message,
        )
        self.model.set_duration(identity, None)

    def thumbnail_loaded(self, request_id, url, image):
        if request_id == self.request_id:
            evicted_url = self.model.set_thumbnail(url, image)
            if evicted_url:
                self.requested_thumbnails.discard(evicted_url)
            if self.current_video_item is not None:
                current_url = (
                    self.current_video_item.get("thumbnail")
                    or self.current_video_item.get("catalog_poster")
                )
                if current_url == url:
                    self.update_player_cover(self.current_video_item)

    def check_scroll(self, value):
        self.load_visible_thumbnails()
        scrollbar = self.view.verticalScrollBar()
        if (
            self.has_more
            and not self.loading
            and scrollbar.maximum() > 0
            and value >= scrollbar.maximum() * 0.88
        ):
            self.load_more()

    def open_video(self, index):
        item = self.model.item_at(index.row())
        if not item:
            return
        self.play_home_item(item)

    def show_home_context_menu(self, position):
        index = self.view.indexAt(position)
        item = self.model.item_at(index.row()) if index.isValid() else None
        if not item:
            return
        menu = QMenu(self)
        play_action = menu.addAction("Play now")
        queue_action = menu.addAction("Add to play queue")
        playlist_action = menu.addAction("Save to playlist")
        selected_action = menu.exec(
            self.view.viewport().mapToGlobal(position)
        )
        if selected_action == play_action:
            self.play_home_item(item)
        elif selected_action == queue_action:
            self.enqueue_home_item(item)
        elif selected_action == playlist_action:
            self.save_playlist_item(item)

    @staticmethod
    def queue_item_key(item):
        if isinstance(item, dict):
            local_path = item.get("local_path") or item.get("path")
            if local_path:
                return "local:" + os.path.normcase(
                    os.path.abspath(str(local_path))
                )
            source = str(item.get("source") or "").casefold()
            source_context = str(
                item.get("instance_url") or item.get("provider") or ""
            ).casefold()
            identity = item.get("source_id") or item.get("id")
            if identity:
                return f"{source}:{source_context}:{identity}".casefold()
            title = " ".join(
                str(item.get("title") or "").casefold().split()
            )
            return f"{source}:{source_context}:title:{title}"
        return "local:" + os.path.normcase(os.path.abspath(str(item)))

    @staticmethod
    def playback_item_title(item):
        if isinstance(item, dict):
            return item.get("title") or "Online media"
        return Path(item).stem

    def enqueue_home_item(self, item):
        key = self.queue_item_key(item)
        if any(self.queue_item_key(queued) == key for queued in self.playback_items):
            self.play_queue_status_label.setText(
                f"{self.playback_item_title(item)} is already in the queue."
            )
            return
        self.playback_items.append(dict(item) if isinstance(item, dict) else item)
        self.refresh_play_queue()
        self.show_confirmation_toast(
            f"Added to queue: {self.playback_item_title(item)}."
        )

    def play_home_item(self, item):
        key = self.queue_item_key(item)
        queued_index = next(
            (
                index
                for index, queued in enumerate(self.playback_items)
                if self.queue_item_key(queued) == key
            ),
            None,
        )
        if queued_index is None:
            upcoming = (
                self.playback_items[self.playback_index + 1:]
                if self.playback_index >= 0
                else list(self.playback_items)
            )
            playable_item = dict(item) if isinstance(item, dict) else item
            self.playback_items = [playable_item] + [
                queued for queued in upcoming
                if self.queue_item_key(queued) != key
            ]
            self.playback_index = 0
        else:
            self.playback_index = queued_index
            playable_item = self.playback_items[queued_index]
        self.play_queue_status_label.setText(
            f"Now playing: {self.playback_item_title(playable_item)}."
        )
        self.play_video_item(playable_item)
        if self.local_audio_path(playable_item) is None:
            self.show_player_page()
        self.refresh_play_queue()

    def update_player_cover(self, item):
        self.player_artwork_request_id += 1
        request_id = self.player_artwork_request_id
        self.player_artwork_error = None
        audio_path = self.local_audio_path(item)
        if audio_path is not None:
            self.set_player_artwork_image(QImage())
            worker = MusicArtworkWorker(
                request_id,
                audio_path,
                self.lookup_missing_music_art_online,
            )
            self.music_artwork_signals[request_id] = worker.signals
            worker.signals.loaded.connect(self.music_artwork_loaded)
            worker.signals.failed.connect(self.music_artwork_failed)
            self.thread_pool.start(worker)
            return
        url = item.get("thumbnail") or item.get("catalog_poster")
        image = self.model.images.get(url) if url else None
        self.set_player_artwork_image(
            image if image is not None else QImage()
        )

    def set_player_artwork_image(self, image):
        self.player_artwork_image = image.copy() if not image.isNull() else QImage()
        if self.player_artwork_image.isNull():
            self.player_cover.setPixmap(QPixmap())
            if (
                self.current_video_item is not None
                and self.local_audio_path(self.current_video_item) is not None
            ):
                self.player_cover.setText("")
                self.player_cover.setPixmap(
                    create_music_note_icon(
                        40,
                        self.theme_colors()["accent_text"],
                    )
                )
            else:
                self.player_cover.setText(
                    "♫" if self.current_video_item is None else ""
                )
        else:
            self.player_cover.setText("")
            self.player_cover.setPixmap(
                QPixmap.fromImage(self.player_artwork_image).scaled(
                    self.player_cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.position_immersive_audio_artwork()

    def update_player_video_preview(self):
        item = self.current_video_item
        if (
            item is None
            or self.local_audio_path(item) is not None
            or self.player_cover.isHidden()
        ):
            return
        if (
            item.get("source") == services.YOUTUBE_SOURCE
            and self.youtube_ready
            and self.play_button.accessibleName() == "Pause"
        ):
            self.send_youtube_command("capture")

    def vlc_video_frame_ready(self, request_id, image, bridge):
        if (
            request_id != self.playback_request_id
            or bridge is not self.vlc_frame_bridge
            or image.isNull()
        ):
            return
        self.player_surface.set_video_frame(image)
        self.set_player_video_preview_image(image)

    def set_player_video_preview_image(self, image):
        if image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        self.player_cover.setText("")
        self.player_cover.setPixmap(
            pixmap.scaled(
                self.player_cover.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def music_artwork_loaded(self, request_id, media_path, image):
        signals = self.music_artwork_signals.pop(request_id, None)
        if signals is not None:
            signals.deleteLater()
        if (
            request_id != self.player_artwork_request_id
            or self.current_video_item is None
            or self.queue_item_key(self.current_video_item)
            != self.queue_item_key({"local_path": media_path})
        ):
            return
        if image.isNull():
            self.set_player_artwork_image(QImage())
            return
        self.set_player_artwork_image(image)

    def music_artwork_failed(self, request_id, media_path, message):
        if (
            request_id == self.player_artwork_request_id
            and self.current_video_item is not None
            and self.queue_item_key(self.current_video_item)
            == self.queue_item_key({"local_path": media_path})
        ):
            self.player_artwork_error = (request_id, message)
            self.player_status.setText(message)

    def play_video_item(self, item, restore=None):
        self.playback_request_id += 1
        request_id = self.playback_request_id
        self.stop_playback_backend()
        self.pending_video_restore = (
            (request_id, restore[0], restore[1]) if restore else None
        )
        self.playback_end_handled = False
        self.restored_music_pending = False
        self.current_video_item = dict(item)
        self.player_surface.set_video_frame(QImage())
        self.current_duration_seconds = 0.0
        self.player_title.setText(item.get("title") or "Now playing")
        self.player_page_title.setText("")
        source_subtitle = str(item.get("source") or "")
        if (
            source_subtitle == services.YOUTUBE_SOURCE
            or source_subtitle.casefold() == "local video"
        ):
            source_subtitle = ""
        subtitle = (
            item.get("artist")
            or item.get("channel")
            or item.get("creator")
            or source_subtitle
            or ""
        )
        self.player_subtitle.setText(str(subtitle))
        self.update_player_cover(item)
        self.player_status.setText("")
        self.elapsed_label.setText("0:00:00")
        self.duration_label.setText("0:00:00")
        self.seek_slider.setValue(0)
        self.seek_slider.setEnabled(False)
        self.set_player_play_state("Play")
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.source_button.setEnabled(
            bool(
                item.get("webpage_url")
                or item.get("url")
                or item.get("catalog_url")
            )
        )
        self.expand_button.setEnabled(True)
        self.fullscreen_button.setEnabled(True)
        self.set_player_loading_overlay(
            True,
            (
                "Loading music…"
                if self.local_audio_path(item) is not None
                else "Loading video…"
            ),
        )
        if item.get("source") == services.YOUTUBE_SOURCE:
            self.player_surface.setAttribute(
                Qt.WidgetAttribute.WA_NativeWindow,
                True,
            )
            surface_id = int(self.player_surface.winId())
            self.start_youtube_playback(item, request_id, surface_id)
            return

        if self.player_surface.testAttribute(
            Qt.WidgetAttribute.WA_NativeWindow
        ):
            self.player_surface.setAttribute(
                Qt.WidgetAttribute.WA_NativeWindow,
                False,
            )
            self.player_surface.destroy()
            self.player_surface.show()

        worker = VlcPlaybackWorker(request_id, item, self.video_rotation)
        self.playback_workers[request_id] = worker
        worker.signals.ready.connect(self.vlc_playback_ready)
        worker.signals.failed.connect(self.vlc_playback_failed)
        self.thread_pool.start(worker)

    def vlc_playback_ready(self, request_id, instance, player):
        self.playback_workers.pop(request_id, None)
        if request_id != self.playback_request_id:
            self.release_vlc_resources(player, instance)
            return
        self.set_player_loading_overlay(False)
        renderer = None
        bridge = None
        artwork_error = self.player_artwork_error
        status_message = (
            artwork_error[1]
            if artwork_error is not None
            and artwork_error[0] == self.player_artwork_request_id
            else ""
        )
        try:
            if os.name != "nt":
                raise RuntimeError(
                    "Embedded VLC playback is currently supported on Windows."
                )
            if self.local_audio_path(self.current_video_item) is None:
                import vlc

                bridge = VlcVideoFrameBridge(self)
                bridge.frame_ready.connect(
                    lambda image, active_request=request_id,
                    active_bridge=bridge:
                    self.vlc_video_frame_ready(
                        active_request,
                        image,
                        active_bridge,
                    )
                )
                renderer = VlcVideoFrameRenderer(vlc, bridge)
                renderer.configure(player)
                self.vlc_frame_bridge = bridge
                self.vlc_frame_renderer = renderer
            player.audio_set_volume(self.volume_slider.value())
            player.audio_set_mute(self.volume_slider.value() == 0)
            if self.playback_speed != 1.0:
                try:
                    if player.set_rate(self.playback_speed) != 0:
                        status_message = (
                            f"Playback speed {self.playback_speed:g}× "
                            "isn't available for this media."
                        )
                except (AttributeError, RuntimeError) as error:
                    status_message = f"Couldn't apply playback speed: {error}"
            if self.audio_equalizer_enabled:
                self.apply_audio_equalizer(player)
                if self.player_status.text():
                    status_message = self.player_status.text()
            if player.play() == -1:
                raise RuntimeError("VLC couldn't start this media stream.")
        except Exception as error:
            self.release_vlc_resources(player, instance, renderer)
            if self.vlc_frame_renderer is renderer:
                self.vlc_frame_renderer = None
                self.vlc_frame_bridge = None
            if bridge is not None:
                bridge.deleteLater()
            self.show_playback_error(f"Couldn't play this media: {error}")
            return
        self.vlc_instance = instance
        self.vlc_player = player
        self.set_player_play_state("Pause")
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(True)
        self.volume_slider.setEnabled(True)
        self.player_status.setText(status_message)
        self.playback_timer.start()
        if self.video_enhancements_enabled:
            QTimer.singleShot(
                250,
                lambda active_request=request_id:
                self.apply_video_enhancements()
                if active_request == self.playback_request_id
                else None,
            )
        if self.zoom_to_fill:
            self.apply_video_zoom()
        restore = self.pending_video_restore
        if restore is not None and restore[0] == request_id:
            self.pending_video_restore = None
            QTimer.singleShot(
                250,
                lambda active_request=request_id, position=restore[1],
                was_playing=restore[2]:
                self.restore_player_position(
                    active_request, position, was_playing
                ),
            )
        self.save_last_music_playback()
        if self.current_video_item is not None:
            self.add_history(
                self.current_video_item.get("title"),
                "played",
            )

    def vlc_playback_failed(self, request_id, message):
        self.playback_workers.pop(request_id, None)
        if request_id == self.playback_request_id:
            self.set_player_loading_overlay(False)
            self.show_playback_error(f"Couldn't play this media: {message}")

    @staticmethod
    def release_vlc_resources(player, instance, renderer=None):
        if player is not None:
            try:
                player.stop()
            except Exception:
                logging.warning(
                    "Couldn't stop the VLC media player.",
                    exc_info=True,
                )
        if renderer is not None:
            renderer.close()
        if player is not None:
            try:
                player.release()
            except Exception:
                logging.warning(
                    "Couldn't release the VLC media player.",
                    exc_info=True,
                )
        if instance is not None:
            try:
                instance.release()
            except Exception:
                logging.warning(
                    "Couldn't release the VLC instance.",
                    exc_info=True,
                )

    def stop_playback_backend(self):
        self.playback_timer.stop()
        self.volume_apply_timer.stop()
        self.player_video_preview_timer.stop()
        self.youtube_ready = False
        self.youtube_output_buffer.clear()
        process = self.youtube_process
        self.youtube_process = None
        if process is not None:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.terminate()
                if not process.waitForFinished(700):
                    process.kill()
                    process.waitForFinished(1000)
            process.deleteLater()

        player = self.vlc_player
        instance = self.vlc_instance
        renderer = self.vlc_frame_renderer
        bridge = self.vlc_frame_bridge
        self.vlc_player = None
        self.vlc_instance = None
        self.vlc_frame_renderer = None
        self.vlc_frame_bridge = None
        self.release_vlc_resources(player, instance, renderer)
        if bridge is not None:
            bridge.deleteLater()

    def return_to_home(self):
        if self.immersive_player_active:
            self.exit_immersive_player()
        elif self.isFullScreen():
            self.showNormal()
            self.set_fullscreen_button_state(False)
        self.set_player_loading_overlay(False)
        if not HOME_FEED_ENABLED:
            self.show_video_library()
            return
        self.set_active_page_label("Home")
        for name, button in self.sidebar_buttons.items():
            button.setChecked(name == "Home")
        self.content_stack.setCurrentWidget(self.home_page)
        if not HOME_FEED_ENABLED:
            self.home_feed_stack.setCurrentWidget(
                self.home_under_construction_page
            )

    def show_player_page(self):
        if self.current_video_item is not None:
            self.content_stack.setCurrentWidget(self.player_page)
            self.set_active_page_label("Player")

    def install_player_activity_filters(self):
        widgets = [
            self.player_container,
            self.player_surface,
            self.player_overlay_host,
            self.player_bar,
            *self.player_bar.findChildren(QWidget),
        ]
        self.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            self.spacebar_playback_event_filter = (
                SpacebarPlaybackEventFilter(self)
            )
            app.installEventFilter(self.spacebar_playback_event_filter)
        for widget in widgets:
            widget.installEventFilter(self)
            widget.setMouseTracking(True)

    def handle_player_surface_double_click(self):
        if self.current_video_item is None:
            return False
        self.player_surface_click_timer.stop()
        self.player_surface_click_release_suppressed = True
        self.toggle_fullscreen()
        self.show_player_controls()
        return True

    def handle_player_surface_release(self, event):
        position = event.globalPosition().toPoint()
        surface_rect = QRect(
            self.player_surface.mapToGlobal(QPoint(0, 0)),
            self.player_surface.size(),
        )
        if not surface_rect.contains(position):
            return False
        if self.player_bar.isVisible():
            player_bar_rect = QRect(
                self.player_bar.mapToGlobal(QPoint(0, 0)),
                self.player_bar.size(),
            )
            if player_bar_rect.contains(position):
                return False
        if self.player_surface_click_release_suppressed:
            self.player_surface_click_release_suppressed = False
            return True
        if self.current_video_item is not None or self.restored_music_pending:
            self.player_surface_click_timer.start()
            self.show_player_controls()
            return True
        return False

    def eventFilter(self, watched, event):
        if (
            watched is not self.player_surface
            and event.type()
            in {
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonDblClick,
            }
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.player_surface_click_timer.stop()
            self.player_surface_click_release_suppressed = False
        player_surfaces = (self.player_surface, self.player_overlay_host)
        if (
            watched in player_surfaces
            and event.type() == QEvent.Type.MouseButtonDblClick
        ):
            if event.button() == Qt.MouseButton.LeftButton:
                self.handle_player_surface_double_click()
                event.accept()
                return True
        elif (
            watched in player_surfaces
            and event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if self.handle_player_surface_release(event):
                event.accept()
                return True
        if (
            watched is self.player_container
            and event.type() == QEvent.Type.Resize
        ):
            self.position_player_overlay_host()
        elif (
            watched is self.player_overlay_host
            and event.type() == QEvent.Type.Resize
        ):
            if self.immersive_player_active:
                self.player_controls_animation.stop()
                self.position_player_bar_overlay()
                self.finish_player_controls_animation()
        elif (
            watched is self.player_surface
            and event.type() == QEvent.Type.Resize
        ):
            self.position_player_loading_overlay()
        elif self.immersive_player_active and event.type() in {
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel,
            QEvent.Type.TouchBegin,
            QEvent.Type.TouchUpdate,
            QEvent.Type.TouchEnd,
            QEvent.Type.KeyPress,
        }:
            self.show_player_controls()
        return super().eventFilter(watched, event)

    def position_player_bar_overlay(self):
        if self.player_bar.parentWidget() is not self.player_overlay_host:
            return
        bar_height = self.immersive_player_bar_height or self.player_bar.height()
        self.player_bar.resize(self.player_overlay_host.width(), bar_height)
        y = (
            self.player_overlay_host.height()
            if self.player_controls_hidden
            else self.player_overlay_host.height() - bar_height
        )
        self.player_bar.setGeometry(
            0,
            y,
            self.player_overlay_host.width(),
            bar_height,
        )

    def position_player_overlay_host(self):
        target = self.player_surface.geometry()
        item = self.current_video_item
        if (
            self.immersive_player_active
            and item is not None
            and self.local_audio_path(item) is None
        ):
            bar_height = max(
                1,
                self.immersive_player_bar_height or self.player_bar.height(),
            )
            target.setTop(max(target.top(), target.bottom() - bar_height + 1))
        if self.player_overlay_host.geometry() != target:
            self.player_overlay_host.setGeometry(target)
        self.position_player_loading_overlay()
        if self.immersive_player_active:
            self.position_player_bar_overlay()
            self.position_immersive_audio_artwork()

    def position_immersive_audio_artwork(self):
        artwork = getattr(self, "immersive_audio_artwork", None)
        if artwork is None:
            return
        item = self.current_video_item
        if (
            not self.immersive_player_active
            or item is None
            or self.local_audio_path(item) is None
        ):
            artwork.hide()
            return

        host_width = self.player_overlay_host.width()
        host_height = self.player_overlay_host.height()
        size = max(
            128,
            min(256, round(min(host_width * 0.24, host_height * 0.4))),
        )
        bar_height = self.immersive_player_bar_height or self.player_bar.height()
        margin = 16
        y = max(margin, host_height - bar_height - size - margin)
        artwork.setGeometry(margin, y, size, size)
        artwork_size = max(1, size - 2)

        if not self.player_artwork_image.isNull():
            scaled = QPixmap.fromImage(self.player_artwork_image).scaled(
                QSize(artwork_size, artwork_size),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = max(0, (scaled.width() - artwork_size) // 2)
            y_offset = max(0, (scaled.height() - artwork_size) // 2)
            artwork_pixmap = scaled.copy(
                x,
                y_offset,
                artwork_size,
                artwork_size,
            )
        else:
            artwork_pixmap = create_music_note_icon(
                max(40, artwork_size // 3),
                self.theme_colors()["secondary_text"],
            )
        self.immersive_audio_artwork_image.setPixmap(artwork_pixmap)
        artwork.show()
        artwork.raise_()

    def position_player_loading_overlay(self):
        if not hasattr(self, "player_loading_overlay"):
            return
        self.player_loading_overlay.setGeometry(
            0,
            0,
            self.player_surface.width(),
            self.player_surface.height(),
        )
        center = self.player_loading_overlay.rect().center()
        spinner = self.player_surface_spinner
        spinner.move(
            center.x() - spinner.width() // 2,
            center.y() - spinner.height() // 2,
        )
        label = self.player_loading_label
        label.adjustSize()
        label_width = min(
            self.player_loading_overlay.width() - 24,
            max(label.sizeHint().width(), 160),
        )
        label.setGeometry(
            (self.player_loading_overlay.width() - label_width) // 2,
            center.y() + spinner.height() // 2 + 8,
            label_width,
            label.sizeHint().height(),
        )
        self.player_gesture_overlay.move(
            (self.player_surface.width() - self.player_gesture_overlay.width()) // 2,
            (self.player_surface.height() - self.player_gesture_overlay.height()) // 2,
        )

    def show_player_gesture_indicator(self, state):
        if state not in ("Play", "Pause"):
            return
        self.player_gesture_overlay.setText("▶" if state == "Play" else "Ⅱ")
        self.position_player_loading_overlay()
        self.player_gesture_overlay.show()
        self.player_gesture_overlay.raise_()
        self.player_gesture_overlay_timer.start()

    def handle_player_surface_click(self):
        if (
            self.current_video_item is None
            and not self.restored_music_pending
        ):
            return
        was_playing = self.play_button.accessibleName() == "Pause"
        self.toggle_playback()
        self.show_player_gesture_indicator(
            "Play" if was_playing else "Pause"
        )

    def set_player_loading_overlay(self, loading, message="Loading video…"):
        if not hasattr(self, "player_loading_overlay"):
            return
        self.player_loading_label.setText(message)
        self.player_surface_spinner.set_loading(loading)
        if loading:
            self.player_gesture_overlay_timer.stop()
            self.player_gesture_overlay.hide()
            self.position_player_overlay_host()
            self.position_player_loading_overlay()
            if self.immersive_player_active:
                self.player_overlay_host.hide()
            self.player_loading_overlay.show()
            self.player_loading_overlay.raise_()
        else:
            self.player_loading_overlay.hide()
            if getattr(self, "immersive_player_active", False):
                self.position_player_overlay_host()
                self.player_overlay_host.show()
                self.player_overlay_host.raise_()
                self.position_player_bar_overlay()
            else:
                self.player_overlay_host.hide()

    def animate_player_bar_overlay(self, visible):
        if self.player_bar.parentWidget() is not self.player_overlay_host:
            return
        self.player_controls_animation.stop()
        bar_height = self.immersive_player_bar_height or self.player_bar.height()
        target_y = (
            self.player_overlay_host.height() - bar_height
            if visible
            else self.player_overlay_host.height()
        )
        self.player_controls_animation.setStartValue(self.player_bar.pos())
        self.player_controls_animation.setEndValue(QPoint(0, target_y))
        self.player_controls_animation.start()

    def finish_player_controls_animation(self):
        if self.immersive_player_active and self.player_controls_hidden:
            self.player_overlay_host.hide()

    def show_player_controls(self):
        if not self.immersive_player_active:
            return
        self.unsetCursor()
        self.player_surface.unsetCursor()
        self.player_overlay_host.unsetCursor()
        self.player_bar.unsetCursor()
        if self.player_controls_hidden:
            self.player_controls_hidden = False
            if self.player_overlay_host.isHidden():
                self.player_overlay_host.show()
                self.player_overlay_host.raise_()
            if self.player_bar.isHidden():
                self.player_bar.show()
            self.animate_player_bar_overlay(True)
        elif self.player_overlay_host.isHidden():
            self.player_overlay_host.show()
            self.player_overlay_host.raise_()
            self.player_bar.show()
            self.position_player_bar_overlay()
        self.player_controls_timer.start()

    def check_player_pointer_activity(self):
        if not self.immersive_player_active:
            self.player_pointer_watch_timer.stop()
            return
        position = QCursor.pos()
        if position == self.player_pointer_last_position:
            return
        self.player_pointer_last_position = position
        if self.frameGeometry().contains(position):
            self.show_player_controls()

    def hide_player_controls(self):
        if (
            not self.immersive_player_active
        ):
            return
        if self.player_controls_hidden:
            return
        self.player_controls_hidden = True
        blank_cursor = Qt.CursorShape.BlankCursor
        self.setCursor(blank_cursor)
        self.player_surface.setCursor(blank_cursor)
        self.player_overlay_host.setCursor(blank_cursor)
        self.player_bar.setCursor(blank_cursor)
        self.animate_player_bar_overlay(False)

    def enter_immersive_player(self):
        self.was_maximized_before_immersive = self.isMaximized()
        self.was_fullscreen_before_immersive = self.isFullScreen()
        self.was_zoom_before_immersive = self.zoom_to_fill
        self.immersive_player_bar_height = self.player_bar.height()
        self.immersive_player_active = True
        self.set_active_page_label("Player")
        self.sidebar.hide()
        self.app_toolbar.hide()
        self.player_page_header.hide()
        self.player_status.hide()
        self.player_cover.hide()
        self.player_page_layout.setContentsMargins(0, 0, 0, 0)
        self.player_page_layout.setSpacing(0)
        self.content_stack.setCurrentWidget(self.player_page)
        self.showFullScreen()

        self.player_layers.removeWidget(self.player_overlay_host)
        self.root_layout.removeWidget(self.player_bar)
        self.player_bar.setParent(self.player_overlay_host)
        self.player_bar.setProperty("overlay", True)
        self.player_bar.style().unpolish(self.player_bar)
        self.player_bar.style().polish(self.player_bar)
        self.player_overlay_host.show()
        self.player_overlay_host.raise_()
        self.player_bar.show()
        self.position_player_overlay_host()
        self.zoom_to_fill = True
        if self.current_video_item is not None:
            if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
                self.send_youtube_command("zoom", enabled=True)
            else:
                QTimer.singleShot(0, self.apply_video_zoom)
        self.player_controls_hidden = False
        self.position_player_overlay_host()
        self.position_player_bar_overlay()
        self.player_bar.raise_()
        self.position_immersive_audio_artwork()
        self.set_fullscreen_button_state(True)
        self.player_controls_timer.setInterval(3000)
        self.player_controls_timer.start()
        self.player_pointer_last_position = QCursor.pos()
        self.player_pointer_watch_timer.start()
        self.update_player_transport_icons()
        QTimer.singleShot(0, self.position_player_overlay_host)
        QTimer.singleShot(100, self.position_player_overlay_host)
        QTimer.singleShot(500, self.position_player_overlay_host)

    def exit_immersive_player(self):
        if not self.immersive_player_active:
            return
        self.player_controls_timer.stop()
        self.player_pointer_watch_timer.stop()
        self.player_controls_animation.stop()
        self.unsetCursor()
        self.player_surface.unsetCursor()
        self.player_overlay_host.unsetCursor()
        self.player_bar.unsetCursor()
        self.immersive_player_active = False
        self.player_controls_hidden = False
        self.immersive_audio_artwork.hide()
        self.player_overlay_host.hide()
        self.player_layers.addWidget(self.player_overlay_host)
        self.player_bar.setParent(None)
        self.player_bar.setProperty("overlay", False)
        self.player_bar.style().unpolish(self.player_bar)
        self.player_bar.style().polish(self.player_bar)
        self.root_layout.addWidget(self.player_bar)
        self.player_bar.show()
        self.sidebar.setVisible(self.sidebar_visible)
        self.app_toolbar.show()
        self.update_sidebar_toggle_button()
        self.player_page_header.hide()
        self.player_cover.show()
        if self.player_status.text():
            self.player_status.show()
        else:
            self.player_status.hide()
        self.player_page_layout.setContentsMargins(0, 0, 0, 0)
        self.player_page_layout.setSpacing(0)
        if self.was_fullscreen_before_immersive:
            self.showFullScreen()
        elif self.was_maximized_before_immersive:
            self.showMaximized()
        else:
            self.showNormal()
        self.set_fullscreen_button_state(False)
        self.update_player_transport_icons()
        self.player_controls_timer.setInterval(3000)
        self.zoom_to_fill = self.was_zoom_before_immersive
        if self.current_video_item is not None:
            if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
                self.send_youtube_command(
                    "zoom",
                    enabled=self.zoom_to_fill,
                )
            else:
                QTimer.singleShot(0, self.apply_video_zoom)

    def toggle_fullscreen(self):
        if self.immersive_player_active:
            self.exit_immersive_player()
        else:
            self.enter_immersive_player()

    def toggle_mini_player(self):
        if self.mini_player_active:
            return self.exit_mini_player()
        has_restored_music = (
            self.restored_music_pending
            and 0 <= self.playback_index < len(self.playback_items)
        )
        if self.current_video_item is None and not has_restored_music:
            self.player_status.setText(
                "Load media before opening the mini player."
            )
            return False
        if self.immersive_player_active:
            self.exit_immersive_player()

        self.mini_player_restore_state = {
            "geometry": self.geometry(),
            "window_flags": self.windowFlags(),
            "minimum_size": self.minimumSize(),
            "maximized": self.isMaximized(),
            "fullscreen": self.isFullScreen(),
            "sidebar_visible": not self.sidebar.isHidden(),
            "toolbar_visible": not self.app_toolbar.isHidden(),
            "page": self.content_stack.currentWidget(),
            "page_name": self.current_page_name,
            "player_status_visible": not self.player_status.isHidden(),
            "player_header_visible": not self.player_page_header.isHidden(),
            "compact_controls": {
                "cover_visible": not self.player_cover.isHidden(),
                "shuffle_visible": not self.shuffle_button.isHidden(),
                "previous_visible": not self.previous_button.isHidden(),
                "next_visible": not self.next_button.isHidden(),
                "repeat_visible": not self.repeat_button.isHidden(),
                "volume_slider_width": self.volume_slider.width(),
                "title_size_policy": self.player_title.sizePolicy(),
            },
        }
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        self.content_stack.setCurrentWidget(self.player_page)
        self.set_active_page_label("Mini player")
        self.sidebar.hide()
        self.app_toolbar.hide()
        self.player_status.hide()
        self.player_page_header.hide()
        self.player_cover.hide()
        self.shuffle_button.hide()
        self.previous_button.hide()
        self.next_button.hide()
        self.repeat_button.hide()
        self.volume_slider.setFixedWidth(80)
        self.player_title.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.setMinimumSize(520, 360)
        self.setWindowFlag(
            Qt.WindowType.WindowStaysOnTopHint,
            True,
        )
        self.resize(520, 360)
        self.show()
        self.mini_player_active = True
        self.picture_in_picture_button.setAccessibleName(
            "Exit mini player"
        )
        self.picture_in_picture_button.setToolTip(
            "Exit mini player (Ctrl+M)"
        )
        return True

    def exit_mini_player(self):
        state = self.mini_player_restore_state
        if not self.mini_player_active or state is None:
            return False
        self.mini_player_active = False
        self.mini_player_restore_state = None
        self.setWindowFlags(state["window_flags"])
        self.setMinimumSize(state["minimum_size"])
        self.content_stack.setCurrentWidget(state["page"])
        self.set_active_page_label(state["page_name"])
        self.sidebar.setVisible(state["sidebar_visible"])
        self.app_toolbar.setVisible(state["toolbar_visible"])
        self.player_status.setVisible(state["player_status_visible"])
        self.player_page_header.setVisible(state["player_header_visible"])
        compact_controls = state["compact_controls"]
        self.player_cover.setVisible(compact_controls["cover_visible"])
        self.shuffle_button.setVisible(compact_controls["shuffle_visible"])
        self.previous_button.setVisible(compact_controls["previous_visible"])
        self.next_button.setVisible(compact_controls["next_visible"])
        self.repeat_button.setVisible(compact_controls["repeat_visible"])
        self.volume_slider.setFixedWidth(
            compact_controls["volume_slider_width"]
        )
        self.player_title.setSizePolicy(
            compact_controls["title_size_policy"]
        )
        self.picture_in_picture_button.setAccessibleName("Mini player")
        self.picture_in_picture_button.setToolTip("Mini player (Ctrl+M)")
        if state["fullscreen"]:
            self.showFullScreen()
        elif state["maximized"]:
            self.showMaximized()
        else:
            self.showNormal()
            self.setGeometry(state["geometry"])
            self.show()
        return True

    def exit_fullscreen_or_home(self):
        if self.immersive_player_active:
            self.exit_immersive_player()
        else:
            self.return_to_home()

    def bind_player_shortcuts(self):
        shortcuts = {
            "Ctrl+I": self.show_media_properties,
            "Ctrl+Left": lambda: self.seek_by(-10),
            "Ctrl+Right": lambda: self.seek_by(30),
            "Ctrl+Shift+S": self.toggle_shuffle,
            "Ctrl+Shift+E": self.toggle_repeat,
            "F11": self.toggle_fullscreen,
            "Escape": self.exit_fullscreen_or_home,
            "Ctrl+Shift+R": self.rotate_video,
            "Ctrl+Shift+Z": self.toggle_zoom_to_fill,
            "Ctrl+Shift+V": self.open_video_enhancements,
            "Ctrl+Alt+E": self.open_audio_equalizer,
            "Ctrl+M": self.toggle_mini_player,
            "Ctrl+Shift+G": lambda: self.set_playback_speed(0.25),
            "Ctrl+Shift+H": lambda: self.set_playback_speed(0.5),
            "Ctrl+Shift+J": lambda: self.set_playback_speed(1.0),
            "Ctrl+Shift+K": lambda: self.set_playback_speed(1.5),
            "Ctrl+Shift+L": lambda: self.set_playback_speed(2.0),
        }
        self.player_shortcuts = []
        for sequence, callback in shortcuts.items():
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)
            self.player_shortcuts.append(shortcut)

    def build_player_menu(self):
        menu = QMenu(self)
        menu.setObjectName("playerOptionsMenu")
        icon_color = self.theme_colors()["secondary_text"]
        make_icon = lambda kind: QIcon(
            create_player_menu_icon(kind, 18, icon_color)
        )
        properties_action = menu.addAction("Properties")
        properties_action.setIcon(make_icon("properties"))
        properties_action.setShortcut(QKeySequence("Ctrl+I"))
        properties_action.triggered.connect(
            lambda _checked=False: self.show_media_properties()
        )
        item = self.current_video_item
        local_video = self.local_video_path(item) if item is not None else None
        if local_video is not None and local_video.is_file():
            clipchamp_action = menu.addAction("Edit with Clipchamp")
            clipchamp_action.setIcon(make_icon("clipchamp"))
            clipchamp_launcher = self.find_clipchamp_launcher(
                include_store_apps=False
            )
            clipchamp_action.setEnabled(clipchamp_launcher is not None)
            if clipchamp_launcher is None:
                clipchamp_action.setToolTip(
                    "Microsoft Clipchamp's Windows launcher entry "
                    "couldn't be found."
                )
            clipchamp_action.triggered.connect(
                self.edit_current_video_with_clipchamp
            )
        menu.addSeparator()
        equalizer_action = menu.addAction("Equalizer")
        equalizer_action.setIcon(make_icon("equalizer"))
        equalizer_action.setObjectName("playerEqualizerAction")
        equalizer_action.setShortcut(QKeySequence("Ctrl+Alt+E"))
        equalizer_action.setEnabled(
            item is None
            or item.get("source") != services.YOUTUBE_SOURCE
        )
        equalizer_action.triggered.connect(self.open_audio_equalizer)
        menu.addSeparator()
        speed_menu = menu.addMenu("Speed")
        speed_menu.setObjectName("playerSpeedMenu")
        speed_menu.menuAction().setIcon(make_icon("speed"))
        for rate in (0.25, 0.5, 1.0, 1.5, 2.0):
            action = speed_menu.addAction(f"{rate:g}×")
            action.setCheckable(True)
            action.setChecked(rate == self.playback_speed)
            action.triggered.connect(
                lambda _checked=False, value=rate:
                self.set_playback_speed(value)
            )
        back_action = menu.addAction("Skip back 10 seconds")
        back_action.setIcon(make_icon("back"))
        back_action.setShortcut(QKeySequence("Ctrl+Left"))
        back_action.triggered.connect(lambda: self.seek_by(-10))
        forward_action = menu.addAction("Skip forward 30 seconds")
        forward_action.setIcon(make_icon("forward"))
        forward_action.setShortcut(QKeySequence("Ctrl+Right"))
        forward_action.triggered.connect(lambda: self.seek_by(30))
        menu.addSeparator()
        video_menu = menu.addMenu("Video settings")
        video_menu.setObjectName("playerVideoSettingsMenu")
        video_menu.menuAction().setIcon(make_icon("enhancements"))
        rotate_action = video_menu.addAction("Rotate video 90°")
        rotate_action.setIcon(make_icon("rotate"))
        rotate_action.setShortcut(QKeySequence("Ctrl+Shift+R"))
        rotate_action.triggered.connect(self.rotate_video)
        zoom_action = video_menu.addAction("Zoom to fill")
        zoom_action.setIcon(make_icon("zoom"))
        zoom_action.setCheckable(True)
        zoom_action.setChecked(self.zoom_to_fill)
        zoom_action.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        zoom_action.triggered.connect(self.toggle_zoom_to_fill)
        enhancements_action = video_menu.addAction("Video enhancements")
        enhancements_action.setIcon(make_icon("enhancements"))
        enhancements_action.setShortcut(QKeySequence("Ctrl+Shift+V"))
        enhancements_action.triggered.connect(self.open_video_enhancements)
        menu.addSeparator()
        stop_action = menu.addAction("Stop playback")
        stop_action.setIcon(make_icon("stop"))
        stop_action.setEnabled(self.current_video_item is not None)
        stop_action.triggered.connect(self.stop_playback)

        return menu

    @staticmethod
    def local_video_path(item):
        if not isinstance(item, dict):
            return None
        value = item.get("local_path") or item.get("path")
        if not isinstance(value, (str, os.PathLike)):
            return None
        path = Path(value)
        if path.suffix.lower() not in services.VIDEO_FILE_EXTENSIONS:
            return None
        return path

    @staticmethod
    def find_clipchamp_launcher(include_store_apps=True):
        candidates = [
            shutil.which("Clipchamp.exe"),
        ]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(str(
                Path(local_app_data)
                / "Microsoft"
                / "WindowsApps"
                / "Clipchamp.exe"
            ))
        for environment_key in ("APPDATA", "PROGRAMDATA"):
            base_path = os.environ.get(environment_key)
            if not base_path:
                continue
            start_menu = (
                Path(base_path)
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
            )
            candidates.extend(
                str(start_menu / shortcut_name)
                for shortcut_name in (
                    "Clipchamp.lnk",
                    "Microsoft Clipchamp.lnk",
                )
            )
        for candidate in candidates:
            if candidate:
                path = Path(candidate)
                if path.is_file():
                    return path
        if not include_store_apps:
            return None
        command = (
            "Get-StartApps | Where-Object { "
            "$_.Name -eq 'Microsoft Clipchamp' "
            "-or $_.Name -eq 'Clipchamp' "
            "} | Select-Object -First 1 -ExpandProperty AppID"
        )
        try:
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    command,
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            logging.warning(
                "Couldn't query Windows for the Microsoft Clipchamp app entry.",
                exc_info=True,
            )
            return None
        if result.returncode != 0:
            logging.warning(
                "Windows couldn't query the Microsoft Clipchamp app entry: %s",
                result.stderr.strip() or "PowerShell returned an error.",
            )
            return None
        app_id = result.stdout.strip().splitlines()
        if app_id:
            return f"shell:AppsFolder\\{app_id[0].strip()}"
        return None

    def launch_video_with_clipchamp(self, path):
        if not path.is_file():
            self.show_confirmation_toast(
                "This video is no longer available."
            )
            return False
        launcher = self.find_clipchamp_launcher()
        if launcher is None:
            self.show_confirmation_toast(
                "Couldn't find Microsoft Clipchamp's Windows app entry. "
                "Clipchamp may be installed without a registered launcher."
            )
            return False
        try:
            if isinstance(launcher, str) and launcher.startswith(
                "shell:AppsFolder\\"
            ):
                os.startfile(launcher)
                self.show_confirmation_toast(
                    "Opened Microsoft Clipchamp. Import the selected video "
                    "from the app."
                )
            else:
                os.startfile(
                    str(launcher),
                    arguments=subprocess.list2cmdline([str(path)]),
                )
                self.show_confirmation_toast(
                    "Opened Microsoft Clipchamp with the selected video."
                )
        except (AttributeError, OSError, TypeError) as error:
            self.show_confirmation_toast(
                f"Couldn't open Microsoft Clipchamp: {error}"
            )
            return False
        return True

    def edit_current_video_with_clipchamp(self):
        path = self.local_video_path(self.current_video_item)
        if path is None or not path.is_file():
            self.show_confirmation_toast(
                "Clipchamp editing is available for local video files only."
            )
            return False
        return self.launch_video_with_clipchamp(path)

    def player_menu_popup_position(self, menu):
        screen = QApplication.screenAt(
            self.player_more_button.mapToGlobal(
                self.player_more_button.rect().center()
            )
        ) or self.screen() or QApplication.primaryScreen()
        if screen is None:
            raise RuntimeError(
                "No screen is available to show the player menu."
            )
        available = screen.availableGeometry()
        menu.setMaximumSize(
            max(1, available.width() - 16),
            max(1, available.height() - 16),
        )
        menu.setMinimumWidth(min(320, max(1, available.width() - 16)))
        menu.ensurePolished()
        menu.adjustSize()
        menu_size = menu.sizeHint()
        button_top = self.player_more_button.mapToGlobal(QPoint(0, 0))
        popup_x = (
            button_top.x()
            + self.player_more_button.width()
            - menu_size.width()
        )
        popup_y = button_top.y() - menu_size.height() - 10
        if popup_y < available.top():
            popup_y = button_top.y() + self.player_more_button.height() + 10
        popup_x = max(
            available.left(),
            min(
                popup_x,
                available.right() - menu_size.width() + 1,
            ),
        )
        popup_y = max(
            available.top(),
            min(
                popup_y,
                available.bottom() - menu_size.height() + 1,
            ),
        )
        return QPoint(popup_x, popup_y)

    def open_player_menu(self):
        menu = self.build_player_menu()
        menu.exec(self.player_menu_popup_position(menu))

    def set_playback_speed(self, rate):
        if rate not in (0.25, 0.5, 1.0, 1.5, 2.0):
            return False
        if self.current_video_item is not None:
            if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
                self.player_status.setText(
                    "Playback speed controls are available for VLC media only."
                )
                return False
            if self.vlc_player is not None:
                try:
                    if self.vlc_player.set_rate(rate) != 0:
                        self.player_status.setText(
                            f"Playback speed {rate:g}× isn't available for this media."
                        )
                        return False
                except (AttributeError, RuntimeError) as error:
                    self.player_status.setText(
                        f"Couldn't change playback speed: {error}"
                    )
                    return False
        self.playback_speed = rate
        if self.current_video_item is not None:
            self.player_status.setText(f"Playback speed: {rate:g}×")
        return True

    def apply_audio_equalizer(self, player=None):
        if player is None:
            player = self.vlc_player
        if player is None:
            if (
                not self.audio_equalizer_enabled
                and self.audio_equalizer_handle is not None
            ):
                try:
                    self.audio_equalizer_handle.release()
                except (AttributeError, RuntimeError) as error:
                    self.player_status.setText(
                        f"Couldn't release the audio equalizer: {error}"
                    )
                    return False
                self.audio_equalizer_handle = None
            return True
        if (
            self.current_video_item is not None
            and self.current_video_item.get("source") == services.YOUTUBE_SOURCE
        ):
            self.player_status.setText(
                "The audio equalizer is available for VLC media only."
            )
            return False
        equalizer = None
        created_equalizer = False
        try:
            if not self.audio_equalizer_enabled:
                if player.set_equalizer(None) != 0:
                    self.player_status.setText(
                        "Couldn't disable the audio equalizer."
                    )
                    return False
                if self.audio_equalizer_handle is not None:
                    self.audio_equalizer_handle.release()
                    self.audio_equalizer_handle = None
                return True

            import vlc

            equalizer = self.audio_equalizer_handle
            created_equalizer = equalizer is None
            if created_equalizer:
                equalizer = vlc.AudioEqualizer()
                if equalizer is None:
                    raise RuntimeError("VLC couldn't create an equalizer.")
            if equalizer.set_preamp(self.audio_equalizer_preamp) != 0:
                raise RuntimeError("VLC couldn't set the equalizer preamp.")
            for index, value in enumerate(self.audio_equalizer_bands):
                if equalizer.set_amp_at_index(value, index) != 0:
                    raise RuntimeError(
                        f"VLC couldn't set equalizer band {index + 1}."
                    )
            if player.set_equalizer(equalizer) != 0:
                raise RuntimeError(
                    "VLC couldn't apply equalizer settings to this media."
                )
            self.audio_equalizer_handle = equalizer
        except (
            ImportError,
            AttributeError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            if created_equalizer and equalizer is not None:
                try:
                    equalizer.release()
                except (AttributeError, RuntimeError):
                    logging.warning(
                        "Couldn't release a failed VLC equalizer.",
                        exc_info=True,
                    )
            self.player_status.setText(
                f"Couldn't apply the audio equalizer: {error}"
            )
            return False
        return True

    def set_audio_equalizer_enabled(self, enabled):
        self.audio_equalizer_enabled = bool(enabled)
        return self.apply_audio_equalizer()

    def set_audio_equalizer_preamp(self, value):
        self.audio_equalizer_preamp = max(-20.0, min(20.0, float(value)))
        return (
            self.apply_audio_equalizer()
            if self.audio_equalizer_enabled
            else True
        )

    def set_audio_equalizer_band(self, index, value):
        if not 0 <= index < len(self.audio_equalizer_bands):
            return False
        self.audio_equalizer_bands[index] = max(
            -20.0,
            min(20.0, float(value)),
        )
        self.audio_equalizer_preset = "Custom"
        return (
            self.apply_audio_equalizer()
            if self.audio_equalizer_enabled
            else True
        )

    def load_audio_equalizer_preset(self, preset_index, preset_name):
        try:
            import vlc

            equalizer = vlc.libvlc_audio_equalizer_new_from_preset(
                preset_index
            )
            if equalizer is None:
                raise RuntimeError(
                    f"VLC couldn't load the {preset_name} preset."
                )
            try:
                band_count = vlc.libvlc_audio_equalizer_get_band_count()
                if band_count != AUDIO_EQUALIZER_BAND_COUNT:
                    raise RuntimeError(
                        "This VLC version exposes an unsupported number of "
                        f"equalizer bands ({band_count})."
                    )
                preamp = float(equalizer.get_preamp())
                bands = [
                    float(equalizer.get_amp_at_index(index))
                    for index in range(band_count)
                ]
            finally:
                equalizer.release()
        except (
            ImportError,
            AttributeError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            self.player_status.setText(
                f"Couldn't load the {preset_name} equalizer preset: {error}"
            )
            return False
        self.audio_equalizer_preamp = preamp
        self.audio_equalizer_bands = bands
        self.audio_equalizer_preset = preset_name
        if self.audio_equalizer_enabled:
            return self.apply_audio_equalizer()
        return True

    def save_audio_equalizer_settings(self):
        keys = (
            "audio_equalizer_enabled",
            "audio_equalizer_preamp",
            "audio_equalizer_bands",
            "audio_equalizer_preset",
        )
        previous = {
            key: (key in self.settings, self.settings.get(key))
            for key in keys
        }
        self.settings.update({
            "audio_equalizer_enabled": self.audio_equalizer_enabled,
            "audio_equalizer_preamp": self.audio_equalizer_preamp,
            "audio_equalizer_bands": list(self.audio_equalizer_bands),
            "audio_equalizer_preset": self.audio_equalizer_preset,
        })
        if self.persist_settings():
            return True
        for key, (had_value, value) in previous.items():
            if had_value:
                self.settings[key] = value
            else:
                self.settings.pop(key, None)
        return False

    def open_audio_equalizer(self):
        try:
            import vlc

            band_count = vlc.libvlc_audio_equalizer_get_band_count()
            if band_count != AUDIO_EQUALIZER_BAND_COUNT:
                raise RuntimeError(
                    "This VLC version exposes an unsupported number of "
                    f"equalizer bands ({band_count})."
                )
            preset_count = vlc.libvlc_audio_equalizer_get_preset_count()
            presets = []
            for index in range(preset_count):
                name = vlc.libvlc_audio_equalizer_get_preset_name(index)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", "replace")
                if not isinstance(name, str) or not name:
                    raise RuntimeError(
                        f"VLC returned an invalid preset name at index {index}."
                    )
                presets.append((index, name))
            frequencies = [
                float(vlc.libvlc_audio_equalizer_get_band_frequency(index))
                for index in range(band_count)
            ]
        except (
            ImportError,
            AttributeError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            self.player_status.setText(
                f"Couldn't open the audio equalizer: {error}"
            )
            QMessageBox.warning(
                self,
                "Audio equalizer unavailable",
                f"Couldn't open the audio equalizer: {error}",
            )
            return False

        dialog = QDialog(self)
        dialog.setWindowTitle("Audio equalizer")
        dialog.setMinimumWidth(760)
        layout = QVBoxLayout(dialog)

        enabled = QCheckBox("Enable audio equalizer")
        enabled.setChecked(self.audio_equalizer_enabled)
        enabled.toggled.connect(self.set_audio_equalizer_enabled)
        layout.addWidget(enabled)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset"))
        preset_combo = QComboBox()
        preset_combo.addItem("Custom")
        for _index, name in presets:
            preset_combo.addItem(name)
        stored_preset_index = next(
            (
                index + 1
                for index, name in presets
                if name == self.audio_equalizer_preset
            ),
            0,
        )
        preset_combo.setCurrentIndex(stored_preset_index)
        preset_row.addWidget(preset_combo, 1)
        layout.addLayout(preset_row)

        preamp_row = QHBoxLayout()
        preamp_row.addWidget(QLabel("Preamp"))
        preamp_slider = QSlider(Qt.Orientation.Horizontal)
        preamp_slider.setRange(-200, 200)
        preamp_slider.setValue(round(self.audio_equalizer_preamp * 10))
        preamp_value_label = QLabel(
            f"{self.audio_equalizer_preamp:.1f} dB"
        )
        preamp_slider.valueChanged.connect(
            lambda value:
            self.set_audio_equalizer_preamp(value / 10)
        )
        preamp_slider.valueChanged.connect(
            lambda value:
            preamp_value_label.setText(f"{value / 10:.1f} dB")
        )
        preamp_slider.valueChanged.connect(
            lambda _value: preset_combo.setCurrentIndex(0)
        )
        preamp_row.addWidget(preamp_slider, 1)
        preamp_row.addWidget(preamp_value_label)
        layout.addLayout(preamp_row)

        bands_layout = QHBoxLayout()
        band_sliders = []
        for index, frequency in enumerate(frequencies):
            column = QVBoxLayout()
            value_label = QLabel(
                f"{self.audio_equalizer_bands[index]:.1f} dB"
            )
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-200, 200)
            slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
            slider.setTickInterval(100)
            slider.setValue(round(self.audio_equalizer_bands[index] * 10))
            slider.valueChanged.connect(
                lambda value, band=index:
                self.set_audio_equalizer_band(band, value / 10)
            )
            slider.valueChanged.connect(
                lambda value, output=value_label:
                output.setText(f"{value / 10:.1f} dB")
            )
            slider.valueChanged.connect(
                lambda _value: preset_combo.setCurrentIndex(0)
            )
            label = (
                f"{frequency / 1000:g} kHz"
                if frequency >= 1000
                else f"{frequency:g} Hz"
            )
            frequency_label = QLabel(label)
            frequency_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(value_label)
            column.addWidget(slider, 1, Qt.AlignmentFlag.AlignHCenter)
            column.addWidget(frequency_label)
            bands_layout.addLayout(column, 1)
            band_sliders.append(slider)
        layout.addLayout(bands_layout, 1)

        def change_preset(combo_index):
            if combo_index <= 0:
                self.audio_equalizer_preset = "Custom"
                return
            preset_index, preset_name = presets[combo_index - 1]
            if not self.load_audio_equalizer_preset(
                preset_index,
                preset_name,
            ):
                return
            preamp_slider.blockSignals(True)
            preamp_slider.setValue(
                round(self.audio_equalizer_preamp * 10)
            )
            preamp_slider.blockSignals(False)
            preamp_value_label.setText(
                f"{self.audio_equalizer_preamp:.1f} dB"
            )
            for slider, value in zip(
                band_sliders,
                self.audio_equalizer_bands,
            ):
                slider.blockSignals(True)
                slider.setValue(round(value * 10))
                slider.blockSignals(False)
            for index, value in enumerate(self.audio_equalizer_bands):
                value_label = (
                    bands_layout.itemAt(index)
                    .layout()
                    .itemAt(0)
                    .widget()
                )
                value_label.setText(f"{value:.1f} dB")

        preset_combo.currentIndexChanged.connect(change_preset)
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.finished.connect(self.save_audio_equalizer_settings)
        dialog.exec()
        return True

    def seek_by(self, seconds):
        if self.current_video_item is None:
            return False
        if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
            duration = self.current_duration_seconds
            current = self.seek_slider.value() / 1000 * duration
            return self.send_youtube_command(
                "seek",
                seconds=max(0, min(duration, current + seconds)),
            )
        if self.vlc_player is None:
            return False
        try:
            current = max(0, self.vlc_player.get_time() / 1000)
            duration_ms = self.vlc_player.get_length()
            duration = duration_ms / 1000 if duration_ms > 0 else None
            target = max(0, current + seconds)
            if duration is not None:
                target = min(duration, target)
            return self.vlc_player.set_time(int(target * 1000)) != -1
        except (AttributeError, RuntimeError, TypeError):
            return False

    def show_media_properties(self, item=None):
        use_current_duration = item is None
        item = item if item is not None else self.current_video_item
        if item is None:
            self.player_status.setText("No media is currently selected.")
            return
        title = str(item.get("title") or "Untitled media")
        path = self.local_audio_path(item)
        if path is None:
            local_path = item.get("local_path") or item.get("path")
            if isinstance(local_path, (str, os.PathLike)):
                path = Path(local_path)

        def display_value(value):
            if isinstance(value, (list, tuple)):
                return ", ".join(str(part) for part in value if part)
            return str(value) if value is not None else ""

        duration = self.current_duration_seconds if use_current_duration else 0
        if duration <= 0:
            duration_value = item.get("duration_seconds")
            duration_ms = item.get("duration_ms")
            if (
                duration_value is None
                and isinstance(duration_ms, (int, float))
                and not isinstance(duration_ms, bool)
            ):
                duration_value = duration_ms / 1000
            duration = services.MediaServices.parse_duration_seconds(
                duration_value or item.get("duration")
            ) or 0

        resolution = display_value(item.get("resolution"))
        frame_rate = item.get("frame_rate") or item.get("fps")
        channels = item.get("audio_channels") or item.get("channels")
        if path is not None and path.is_file():
            try:
                audio = services.MutagenFile(path)
                audio_info = getattr(audio, "info", None)
                if channels is None:
                    channels = getattr(audio_info, "channels", None)
            except (services.MutagenError, OSError, TypeError, ValueError):
                logging.debug(
                    "Couldn't read media properties for %s",
                    path,
                    exc_info=True,
                )
        if not resolution and self.vlc_player is not None:
            try:
                width, height = self.vlc_player.video_get_size()
                if width and height:
                    resolution = f"{width} × {height}"
            except (AttributeError, RuntimeError, TypeError):
                logging.debug(
                    "Couldn't read video resolution for %s",
                    title,
                    exc_info=True,
                )
        if not frame_rate and self.vlc_player is not None:
            try:
                fps = self.vlc_player.get_fps()
                if fps and fps > 0:
                    frame_rate = f"{fps:.3f}".rstrip("0").rstrip(".")
            except (AttributeError, RuntimeError, TypeError, ValueError):
                logging.debug(
                    "Couldn't read video frame rate for %s",
                    title,
                    exc_info=True,
                )

        if channels is not None:
            try:
                channel_count = int(channels)
                channel_layout = {
                    1: "mono",
                    2: "stereo",
                    6: "5.1 surround",
                    8: "7.1 surround",
                }.get(channel_count)
                channels = (
                    f"{channel_count} ({channel_layout})"
                    if channel_layout
                    else f"{channel_count} channels"
                )
            except (TypeError, ValueError):
                channels = display_value(channels)

        item_type = ""
        if path is not None and path.suffix:
            item_type = path.suffix.lower()
        else:
            item_type = display_value(item.get("extension"))
            if not item_type:
                media_url = item.get("url") or item.get("webpage_url") or ""
                item_type = Path(urlparse(str(media_url)).path).suffix.lower()

        colors = self.theme_colors()
        dialog = QDialog(self)
        dialog.setObjectName("mediaPropertiesDialog")
        dialog.setWindowTitle("Properties")
        dialog.setMinimumSize(620, 480)
        dialog.resize(680, 520)
        dialog.setStyleSheet(
            "QDialog#mediaPropertiesDialog { "
            f"background: {colors['window']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; border-radius: 10px; }}"
            "QLabel#mediaPropertiesTitle { "
            f"color: {colors['text']}; font-size: 21px; font-weight: 600; }}"
            "QLabel#mediaPropertyName { "
            f"color: {colors['muted']}; font-size: 13px; }}"
            "QLabel#mediaPropertyValue { "
            f"color: {colors['text']}; font-size: 15px; }}"
            "QFrame#mediaPropertiesDivider { "
            f"background: {colors['border']}; border: 0; max-height: 1px; }}"
            "QPushButton#openMediaLocation { "
            f"background: transparent; color: {colors['accent']}; "
            "border: 0; padding: 2px 0; text-align: left; }"
            "QPushButton#openMediaLocation:hover { text-decoration: underline; }"
            "QPushButton#mediaPropertiesCloseButton { "
            f"background: {colors['surface']}; color: {colors['text']}; "
            f"border: 1px solid {colors['border']}; border-radius: 8px; "
            "padding: 9px 18px; font-size: 14px; }"
            "QPushButton#mediaPropertiesCloseButton:hover { "
            f"background: {colors['hover']}; border-color: {colors['accent']}; }}"
        )

        outer_layout = QVBoxLayout(dialog)
        outer_layout.setContentsMargins(26, 22, 26, 20)
        outer_layout.setSpacing(0)
        heading = QLabel("Properties")
        heading.setObjectName("mediaPropertiesTitle")
        outer_layout.addWidget(heading)
        outer_layout.addSpacing(24)

        properties_layout = QGridLayout()
        properties_layout.setHorizontalSpacing(36)
        properties_layout.setVerticalSpacing(22)
        properties_layout.setColumnStretch(0, 1)
        properties_layout.setColumnStretch(1, 1)

        def add_property(row, column, label_text, value, column_span=1, key=None):
            field = QWidget(dialog)
            field_layout = QVBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(6)
            label = QLabel(label_text)
            label.setObjectName("mediaPropertyName")
            result = QLabel(display_value(value))
            result.setObjectName(
                f"mediaPropertyValue_{key or label_text.lower().replace(' ', '_')}"
            )
            result.setWordWrap(True)
            result.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            field_layout.addWidget(label)
            field_layout.addWidget(result)
            properties_layout.addWidget(field, row, column, 1, column_span)
            return result

        add_property(0, 0, "Title", title, key="title")
        add_property(
            0, 1, "Subtitle",
            item.get("subtitle") or item.get("album"),
            key="subtitle",
        )
        add_property(
            1, 0, "Contributing artists",
            item.get("artist") or item.get("artists"),
            key="artists",
        )
        add_property(
            1, 1, "Length",
            services.MediaServices.format_duration(duration)
            if duration > 0 else "",
            key="length",
        )
        add_property(2, 0, "Genre", item.get("genre"), key="genre")
        add_property(2, 1, "Year", item.get("year"), key="year")
        add_property(3, 0, "Resolution", resolution, key="resolution")
        add_property(3, 1, "Frame rate", frame_rate, key="frame_rate")
        add_property(4, 0, "Audio channels", channels, key="audio_channels")
        add_property(4, 1, "Item type", item_type, key="item_type")
        add_property(
            5, 0, "File location",
            str(path) if path is not None else "",
            column_span=2,
            key="file_location",
        )
        outer_layout.addLayout(properties_layout)
        outer_layout.addSpacing(14)

        location_link = QPushButton("Open file location")
        location_link.setObjectName("openMediaLocation")
        location_link.setFlat(True)
        location_link.setCursor(Qt.CursorShape.PointingHandCursor)
        location_link.setEnabled(path is not None)
        outer_layout.addWidget(location_link, 0, Qt.AlignmentFlag.AlignLeft)

        def open_file_location():
            if path is None:
                return
            folder_url = QUrl.fromLocalFile(str(path.resolve().parent))
            if not QDesktopServices.openUrl(folder_url):
                QMessageBox.warning(
                    dialog,
                    "Unable to open location",
                    "The file location could not be opened.",
                )

        location_link.clicked.connect(open_file_location)
        outer_layout.addStretch(1)

        divider = QFrame(dialog)
        divider.setObjectName("mediaPropertiesDivider")
        outer_layout.addWidget(divider)
        outer_layout.addSpacing(14)
        footer = QHBoxLayout()
        footer.addStretch(1)
        close_button = QPushButton("Close")
        close_button.setObjectName("mediaPropertiesCloseButton")
        close_button.setMinimumWidth(150)
        close_button.clicked.connect(dialog.accept)
        footer.addWidget(close_button)
        outer_layout.addLayout(footer)
        dialog.exec()

    def rotate_video(self):
        item = self.current_video_item
        if item is None or self.vlc_player is None:
            self.player_status.setText("Load a VLC video before rotating it.")
            return False
        if item.get("source") == services.YOUTUBE_SOURCE:
            self.player_status.setText(
                "Rotation is available for VLC video only."
            )
            return False
        try:
            width, height = self.vlc_player.video_get_size()
            if not width or not height:
                self.player_status.setText(
                    "Rotation isn't available for this media."
                )
                return False
            position = max(0, self.vlc_player.get_time())
            was_playing = bool(self.vlc_player.is_playing())
        except (AttributeError, RuntimeError, TypeError) as error:
            self.player_status.setText(f"Couldn't rotate this video: {error}")
            return False
        self.video_rotation = (self.video_rotation + 90) % 360
        self.play_video_item(dict(item), restore=(position, was_playing))
        return True

    def toggle_zoom_to_fill(self):
        if self.current_video_item is None:
            self.player_status.setText("Load media before changing zoom.")
            return False
        self.zoom_to_fill = not self.zoom_to_fill
        if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
            sent = self.send_youtube_command(
                "zoom",
                enabled=self.zoom_to_fill,
            )
            if not sent:
                self.zoom_to_fill = not self.zoom_to_fill
                self.player_status.setText(
                    "The embedded player isn't ready to change zoom."
                )
            return sent
        self.apply_video_zoom()
        return True

    def apply_video_zoom(self):
        if self.vlc_frame_renderer is None:
            return
        self.player_surface.set_zoom_to_fill(self.zoom_to_fill)

    def open_video_enhancements(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Video enhancements")
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        enabled = QCheckBox("Enable video enhancements")
        enabled.setChecked(self.video_enhancements_enabled)
        enabled.toggled.connect(self.set_video_enhancements_enabled)
        layout.addWidget(enabled)

        slider_settings = (
            ("Brightness", "brightness", 0, 200, 100),
            ("Contrast", "contrast", 0, 200, 100),
            ("Saturation", "saturation", 0, 300, 100),
            ("Hue", "hue", 0, 360, 1),
        )
        for label, name, minimum, maximum, scale in slider_settings:
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(minimum, maximum)
            slider.setValue(
                round(self.video_enhancement_values[name] * scale)
            )
            value_label = QLabel(
                f"{self.video_enhancement_values[name]:.2f}"
            )
            slider.valueChanged.connect(
                lambda value, key=name, factor=scale, output=value_label:
                self.set_video_enhancement_value(key, value / factor, output)
            )
            row.addWidget(slider, 1)
            row.addWidget(value_label)
            layout.addLayout(row)
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.exec()

    def set_video_enhancements_enabled(self, enabled):
        self.video_enhancements_enabled = bool(enabled)
        if self.video_enhancements_enabled:
            self.apply_video_enhancements()
        elif self.vlc_player is not None:
            try:
                import vlc

                result = self.vlc_player.video_set_adjust_int(
                    vlc.VideoAdjustOption.Enable, 0
                )
                if result != 0:
                    self.player_status.setText(
                        "This media doesn't support video adjustments."
                    )
            except (ImportError, AttributeError, RuntimeError) as error:
                self.player_status.setText(
                    f"Couldn't disable video enhancements: {error}"
                )

    def set_video_enhancement_value(self, name, value, value_label=None):
        if name not in self.video_enhancement_values:
            return False
        self.video_enhancement_values[name] = float(value)
        if value_label is not None:
            value_label.setText(f"{float(value):.2f}")
        if self.video_enhancements_enabled:
            self.apply_video_enhancements()
        return True

    def apply_video_enhancements(self):
        if not self.vlc_player:
            return
        if (
            self.current_video_item is not None
            and self.current_video_item.get("source") == services.YOUTUBE_SOURCE
        ):
            self.player_status.setText(
                "Video enhancements are available for VLC media only."
            )
            return
        try:
            import vlc

            width, height = self.vlc_player.video_get_size()
            if not width or not height:
                return
            result = self.vlc_player.video_set_adjust_int(
                vlc.VideoAdjustOption.Enable, 1
            )
            if result != 0:
                self.player_status.setText(
                    "This media doesn't support video adjustments."
                )
                return
            options = {
                "brightness": vlc.VideoAdjustOption.Brightness,
                "contrast": vlc.VideoAdjustOption.Contrast,
                "saturation": vlc.VideoAdjustOption.Saturation,
                "hue": vlc.VideoAdjustOption.Hue,
            }
            for name, option in options.items():
                result = self.vlc_player.video_set_adjust_float(
                    option, self.video_enhancement_values[name]
                )
                if result != 0:
                    self.player_status.setText(
                        "This media doesn't support video adjustments."
                    )
                    return
        except (ImportError, AttributeError, RuntimeError) as error:
            self.player_status.setText(
                f"Couldn't apply video enhancements: {error}"
            )

    def restore_player_position(self, request_id, position, was_playing):
        if request_id != self.playback_request_id or self.vlc_player is None:
            return
        try:
            if position:
                self.vlc_player.set_time(position)
            if not was_playing:
                self.vlc_player.pause()
        except (AttributeError, RuntimeError) as error:
            self.player_status.setText(
                f"Couldn't restore the video position: {error}"
            )

    def stop_playback(self):
        self.playback_request_id += 1
        self.stop_playback_backend()
        self.pending_video_restore = None
        self.restored_music_pending = False
        self.set_player_loading_overlay(False)
        self.current_video_item = None
        self.player_title.setText("Nothing playing")
        self.player_page_title.setText("")
        self.player_subtitle.clear()
        self.update_player_cover({})
        self.player_status.setText("Playback stopped.")
        self.set_player_play_state("Play")
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.source_button.setEnabled(False)
        self.expand_button.setEnabled(False)
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.shuffle_button.setEnabled(False)
        self.repeat_button.setEnabled(False)
        self.fullscreen_button.setEnabled(True)
        self.seek_slider.setValue(0)
        self.seek_slider.setEnabled(False)
        self.elapsed_label.setText("0:00:00")
        self.duration_label.setText("0:00:00")

    def start_youtube_playback(self, item, request_id, surface_id):
        video_id = str(item.get("source_id") or item.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            self.set_player_loading_overlay(False)
            self.show_playback_error("This YouTube result has an invalid video ID.")
            return
        helper = (
            Path(services.BASE_DIR)
            / "youtube_webview"
            / "publish"
            / "YoutubeWebViewHost.exe"
        )
        if not helper.is_file():
            self.set_player_loading_overlay(False)
            self.show_playback_error(
                "The embedded YouTube player isn't available."
            )
            return

        process = QProcess(self)
        self.youtube_process = process
        process.setProgram(str(helper))
        process.setArguments([str(surface_id), video_id])
        process.setWorkingDirectory(str(helper.parent))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(
            lambda token=request_id: self.read_youtube_messages(token)
        )
        process.errorOccurred.connect(
            lambda error, token=request_id:
                self.youtube_process_error(error, token)
        )
        process.finished.connect(
            lambda exit_code, _status, token=request_id:
                self.youtube_process_finished(exit_code, token)
        )
        self.player_status.setText("")
        process.start()
        QTimer.singleShot(
            30000,
            lambda token=request_id: self.timeout_youtube_start(token),
        )

    def read_youtube_messages(self, request_id):
        process = self.youtube_process
        if process is None or request_id != self.playback_request_id:
            return
        self.youtube_output_buffer.extend(
            process.readAllStandardOutput().data()
        )
        while b"\n" in self.youtube_output_buffer:
            line, _, remaining = self.youtube_output_buffer.partition(b"\n")
            self.youtube_output_buffer = bytearray(remaining)
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                logging.warning("Ignoring invalid embedded-player output.")
                continue
            if isinstance(message, dict):
                self.handle_youtube_message(message, request_id)

    def handle_youtube_message(self, message, request_id):
        if request_id != self.playback_request_id:
            return
        message_type = message.get("type")
        if message_type == "ready":
            if not self.youtube_ready and self.current_video_item is not None:
                self.add_history(
                    self.current_video_item.get("title"),
                    "played",
                )
            self.youtube_ready = True
            self.set_player_loading_overlay(False)
            self.player_status.setText("")
            self.set_player_play_state("Pause")
            if (
                self.current_video_item is not None
                and self.local_audio_path(self.current_video_item) is None
            ):
                self.player_video_preview_timer.setInterval(1000)
                self.player_video_preview_timer.start()
            self.play_button.setEnabled(True)
            self.volume_slider.setEnabled(True)
            self.apply_pending_volume()
        elif message_type == "time":
            try:
                current = float(message.get("currentTime") or 0)
                duration = float(message.get("duration") or 0)
            except (TypeError, ValueError):
                return
            if (
                not math.isfinite(current)
                or not math.isfinite(duration)
                or current < 0
                or duration < 0
            ):
                return
            self.current_duration_seconds = duration
            if duration > 0:
                blocked = self.seek_slider.blockSignals(True)
                self.seek_slider.setValue(
                    max(0, min(1000, int(current / duration * 1000)))
                )
                self.seek_slider.blockSignals(blocked)
                self.seek_slider.setEnabled(True)
            self.update_player_time(current, duration)
        elif message_type == "gesture":
            action = message.get("action")
            if action == "fullscreen":
                self.toggle_fullscreen()
                self.show_player_controls()
            elif action == "playback" and isinstance(
                message.get("playing"), bool
            ):
                self.show_player_gesture_indicator(
                    "Pause" if message["playing"] else "Play"
                )
                self.show_player_controls()
        elif message_type == "state":
            try:
                state = int(message.get("state"))
            except (TypeError, ValueError):
                return
            if state == 0:
                if not self.playback_end_handled:
                    self.playback_end_handled = True
                    if self.play_next_queue_item():
                        return
                self.set_player_play_state("Replay")
                self.player_status.setText("")
            else:
                self.set_player_play_state(
                    "Pause" if state == 1 else "Play"
                )
        elif message_type == "error":
            self.player_video_preview_timer.stop()
            self.set_player_loading_overlay(False)
            description = message.get("message")
            if not isinstance(description, str) or not description:
                description = "YouTube couldn't play this video."
            self.show_playback_error(description)
            self.play_button.setEnabled(False)
        elif message_type == "frame":
            encoded = message.get("data")
            if not isinstance(encoded, str) or len(encoded) > 200000:
                logging.warning("Ignoring invalid embedded-player frame.")
                return
            try:
                frame_data = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                logging.warning("Ignoring invalid embedded-player frame.")
                return
            frame = QImage.fromData(frame_data)
            if frame.isNull():
                logging.warning("Ignoring unreadable embedded-player frame.")
                return
            self.set_player_video_preview_image(frame)
        elif message_type == "preview_error":
            self.player_video_preview_timer.stop()
            logging.warning(
                "The embedded-player video preview is unavailable: %s",
                message.get("message") or "unknown capture error",
            )

    def youtube_process_error(self, _error, request_id):
        if request_id != self.playback_request_id:
            return
        process = self.youtube_process
        detail = process.errorString() if process is not None else "Unknown error"
        self.youtube_ready = False
        self.player_video_preview_timer.stop()
        self.set_player_loading_overlay(False)
        self.show_playback_error(f"Couldn't start YouTube playback: {detail}")

    def youtube_process_finished(self, exit_code, request_id):
        if request_id != self.playback_request_id or self.current_video_item is None:
            return
        if self.youtube_process is not None:
            process = self.youtube_process
            self.youtube_process = None
            process.deleteLater()
        self.youtube_ready = False
        self.player_video_preview_timer.stop()
        self.set_player_loading_overlay(False)
        self.play_button.setEnabled(False)
        self.seek_slider.setEnabled(False)
        self.show_playback_error(
            f"The embedded YouTube player stopped (exit code {exit_code})."
        )

    def timeout_youtube_start(self, request_id):
        process = self.youtube_process
        if (
            request_id == self.playback_request_id
            and process is not None
            and process.state() != QProcess.ProcessState.NotRunning
            and not self.youtube_ready
        ):
            self.set_player_loading_overlay(False)
            self.player_status.clear()
            logging.warning(
                "The embedded YouTube player did not become ready before timeout."
            )

    def send_youtube_command(self, action, **values):
        process = self.youtube_process
        if (
            not self.youtube_ready
            or process is None
            or process.state() == QProcess.ProcessState.NotRunning
        ):
            return False
        command = json.dumps({"action": action, **values}).encode("utf-8") + b"\n"
        if process.write(command) < 0:
            self.set_player_loading_overlay(False)
            self.show_playback_error("The embedded YouTube player isn't responding.")
            return False
        return True

    def toggle_playback(self):
        if (
            self.restored_music_pending
            and 0 <= self.playback_index < len(self.playback_items)
        ):
            self.play_queue_item(self.playback_index)
            return
        if self.current_video_item is None:
            return
        if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
            if self.play_button.accessibleName() == "Replay":
                self.resume_ended_playback(0)
                return
            self.send_youtube_command("toggle")
            return
        if self.vlc_player is None:
            return
        if self.play_button.accessibleName() == "Replay":
            self.resume_ended_playback(0)
            return
        if self.vlc_player.is_playing():
            self.vlc_player.pause()
            self.set_player_play_state("Play")
        else:
            self.vlc_player.play()
            self.set_player_play_state("Pause")

    def resume_ended_playback(self, seconds):
        if (
            self.current_video_item is None
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            return False
        if self.current_video_item.get("source") == services.YOUTUBE_SOURCE:
            if not self.send_youtube_command("seek", seconds=seconds):
                return False
            if not self.send_youtube_command("play"):
                return False
        elif self.vlc_player is not None:
            try:
                media = self.vlc_player.get_media()
                self.vlc_player.stop()
                if media is not None:
                    self.vlc_player.set_media(media)
                seek_result = self.vlc_player.set_time(int(seconds * 1000))
                if seek_result == -1:
                    self.show_playback_error(
                        "VLC couldn't seek to the selected position."
                    )
                    return False
                if self.vlc_player.play() == -1:
                    self.show_playback_error("VLC couldn't restart this media.")
                    return False
            except (AttributeError, RuntimeError) as error:
                self.show_playback_error(
                    f"Couldn't restart this media: {error}"
                )
                return False
        else:
            return False
        self.playback_end_handled = False
        self.player_status.setText("")
        self.set_player_play_state("Pause")
        return True

    def seek_current_media(self):
        if self.current_duration_seconds <= 0:
            return
        seconds = self.seek_slider.value() / 1000 * self.current_duration_seconds
        if self.play_button.accessibleName() == "Replay":
            self.resume_ended_playback(seconds)
            return
        if (
            self.current_video_item
            and self.current_video_item.get("source") == services.YOUTUBE_SOURCE
        ):
            self.send_youtube_command("seek", seconds=seconds)
        elif self.vlc_player is not None:
            self.vlc_player.set_time(int(seconds * 1000))

    def set_playback_volume(self, value):
        is_muted = value == 0
        if is_muted:
            volume_state = "muted"
        elif value >= 80:
            volume_state = "high"
        elif value >= 45:
            volume_state = "medium"
        else:
            volume_state = "low"
        self.volume_button.setText("")
        if self.volume_button.property("volumeIconState") != volume_state:
            self.volume_button.setIcon(
                QIcon(create_volume_icon(
                    value,
                    muted=is_muted,
                    color=self.player_control_icon_color(),
                ))
            )
            self.volume_button.setProperty("volumeIconState", volume_state)
        volume_label = "Unmute" if is_muted else "Mute"
        self.volume_button.setAccessibleName(volume_label)
        self.volume_button.setToolTip(volume_label)
        if self.vlc_player is not None:
            if not self.volume_apply_timer.isActive():
                self.volume_apply_timer.start()
        elif (
            self.current_video_item is not None
            and self.current_video_item.get("source") == services.YOUTUBE_SOURCE
            and self.youtube_ready
        ):
            if not self.volume_apply_timer.isActive():
                self.volume_apply_timer.start()

    def apply_pending_volume(self):
        self.volume_apply_timer.stop()
        value = self.volume_slider.value()
        if (
            self.current_video_item is not None
            and self.current_video_item.get("source") == services.YOUTUBE_SOURCE
        ):
            self.send_youtube_command("volume", value=value)
        elif self.vlc_player is not None:
            self.vlc_player.audio_set_volume(value)
            self.vlc_player.audio_set_mute(value == 0)

    def update_playback_progress(self):
        if self.vlc_player is None:
            return
        try:
            import vlc

            state = self.vlc_player.get_state()
            current_ms = self.vlc_player.get_time()
            duration_ms = self.vlc_player.get_length()
        except (ImportError, AttributeError, OSError, RuntimeError) as error:
            self.playback_timer.stop()
            self.show_playback_error(f"Playback status unavailable: {error}")
            return

        if duration_ms > 0:
            current = max(0, current_ms) / 1000
            duration = duration_ms / 1000
            self.current_duration_seconds = duration
            blocked = self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(
                max(0, min(1000, int(current / duration * 1000)))
            )
            self.seek_slider.blockSignals(blocked)
            self.seek_slider.setEnabled(True)
            self.update_player_time(current, duration)
        if state == vlc.State.Error:
            self.playback_timer.stop()
            self.show_playback_error("VLC couldn't play this media.")
            self.play_button.setEnabled(False)
        elif state == vlc.State.Ended:
            if not self.playback_end_handled:
                self.playback_end_handled = True
                if self.play_next_queue_item():
                    return
            self.set_player_play_state("Replay")
            self.player_status.setText("")
        else:
            self.set_player_play_state(
                "Pause" if self.vlc_player.is_playing() else "Play"
            )

    def open_source_page(self):
        item = self.current_video_item
        url = (
            (item or {}).get("webpage_url")
            or (item or {}).get("url")
            or (item or {}).get("catalog_url")
        )
        if not url or not QDesktopServices.openUrl(QUrl(url)):
            self.show_playback_error("Couldn't open this item's source page.")

    def show_playback_error(self, message):
        self.player_status.setText(message)
        self.player_subtitle.setText(message)

    def update_player_time(self, current, duration):
        self.elapsed_label.setText(self.format_player_time(current))
        self.duration_label.setText(self.format_player_time(duration))

    @staticmethod
    def format_time(seconds):
        total = max(0, int(seconds))
        return f"{total // 60:02d}:{total % 60:02d}"

    @staticmethod
    def format_player_time(seconds):
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}"

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None and hasattr(
            self,
            "spacebar_playback_event_filter",
        ):
            app.removeEventFilter(self.spacebar_playback_event_filter)
        self.windows_taskbar_thumbnail_toolbar.init_attempted = True
        if self.windows_taskbar_event_filter is not None:
            QApplication.instance().removeNativeEventFilter(
                self.windows_taskbar_event_filter
            )
        self.windows_taskbar_thumbnail_toolbar.close()
        self.player_controls_timer.stop()
        self.player_pointer_watch_timer.stop()
        self.player_controls_animation.stop()
        self.music_library_spinner.set_loading(False)
        self.save_last_music_playback()
        self.playback_request_id += 1
        self.set_player_loading_overlay(False)
        self.stop_playback_backend()
        equalizer = self.audio_equalizer_handle
        self.audio_equalizer_handle = None
        if equalizer is not None:
            try:
                equalizer.release()
            except (AttributeError, RuntimeError):
                logging.warning(
                    "Couldn't release the VLC equalizer.",
                    exc_info=True,
                )
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        confirmation_toast = getattr(self, "confirmation_toast", None)
        if confirmation_toast is not None:
            confirmation_toast.reposition()
        startup_overlay = getattr(self, "startup_overlay", None)
        if startup_overlay is not None and startup_overlay.isVisible():
            startup_overlay.setGeometry(self.rect())
            startup_overlay.raise_()
        if hasattr(self, "playlist_list"):
            self.update_playlist_grid_size()
            self.update_playlist_detail_cover_size()
        sidebar = getattr(self, "sidebar", None)
        if sidebar is not None:
            sidebar_width = max(220, min(310, round(self.width() * 0.22)))
            if sidebar.width() != sidebar_width:
                sidebar.setFixedWidth(sidebar_width)
        if getattr(self, "immersive_player_active", False):
            self.position_player_overlay_host()
            QTimer.singleShot(0, self.position_player_overlay_host)
        if self.zoom_to_fill and self.vlc_player is not None:
            QTimer.singleShot(0, self.apply_video_zoom)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("KielPlay")
    app.setStyle("Fusion")
    app_icon = create_app_window_icon()
    app.setWindowIcon(app_icon)
    window = HomeWindow()
    window.setWindowIcon(app_icon)
    startup_overlay = StartupOverlay(window)
    present_startup_window(window, startup_overlay)
    QTimer.singleShot(
        STARTUP_ICON_DURATION_MS,
        startup_overlay.hide,
    )
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
