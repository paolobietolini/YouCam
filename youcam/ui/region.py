"""Drag a rectangle on any screen to choose the recording area."""
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from ..core import RecordingTarget
from ..geometry import MINIMUM_AREA, Rect
from . import FLOATING, to_qrect

SHADE = QColor(0, 0, 0, 102)


class SelectionWindow(QWidget):
    def __init__(self, screen, finish):
        super().__init__(None, FLOATING)
        self.screen_info = screen
        self._finish = finish
        self._anchor = None
        self._selected = None
        self.setWindowTitle("Select Recording Area")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(to_qrect(screen.geometry))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._anchor = event.position()
            self.activateWindow()

    def mouseMoveEvent(self, event):
        if self._anchor is None:
            return
        point: QPointF = event.position()
        self._selected = QRectF(self._anchor, point).normalized().intersected(QRectF(self.rect()))
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.mouseMoveEvent(event)
        self._anchor = None
        s = self._selected
        if s is None or s.width() < MINIMUM_AREA or s.height() < MINIMUM_AREA:
            return
        origin = self.screen_info.geometry
        selection = Rect(origin.x + round(s.x()), origin.y + round(s.y()),
                         round(s.width()), round(s.height()))
        self._finish(RecordingTarget.region(self.screen_info, selection))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._finish(None)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        if self._selected is not None:
            path.addRect(self._selected)         # odd-even fill leaves a hole
        painter.fillPath(path, SHADE)
        if self._selected is not None:
            painter.setPen(QPen(QColor("white"), 1))
            painter.drawRect(self._selected.adjusted(0.5, 0.5, -0.5, -0.5))
            message = (f"{int(self._selected.width())} × {int(self._selected.height())}"
                       " · Release to select · Esc to cancel")
        else:
            message = "Drag to select a recording area · Esc to cancel"
        font = QFont(self.font())
        font.setPixelSize(18)
        painter.setFont(font)
        painter.setPen(QColor("white"))
        painter.drawText(QRectF(0, 56, self.width(), 32), Qt.AlignmentFlag.AlignCenter, message)


class RegionPicker:
    def __init__(self):
        self.windows = []
        self._completion = None

    @property
    def is_selecting(self):
        return bool(self.windows)

    def select(self, screens, completion):
        if self.windows:
            return
        self._completion = completion
        for screen in screens:
            window = SelectionWindow(screen, self._finish)
            self.windows.append(window)
            window.showFullScreen()
            window.activateWindow()
            window.setFocus()

    def cancel(self):
        if self.is_selecting:
            self._finish(None)

    def _finish(self, target):
        windows, self.windows = self.windows, []
        for window in windows:
            window.hide()
            window.deleteLater()
        callback, self._completion = self._completion, None
        # Finish event handling before the application reacts.
        if callback:
            QTimer.singleShot(0, lambda: callback(target))
