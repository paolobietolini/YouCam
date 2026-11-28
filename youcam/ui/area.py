"""The dimming around a selected area, and its draggable corner dots.

The shading lies entirely outside the area, so it is never part of the movie, and
the dots are hidden while recording."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from ..core import RecordingTarget
from ..geometry import Corner, Rect
from . import FLOATING, to_qrect

HANDLE = 24
PASSIVE = FLOATING | Qt.WindowType.WindowDoesNotAcceptFocus


class ShadeWindow(QWidget):
    def __init__(self):
        super().__init__(None, PASSIVE | Qt.WindowType.WindowTransparentForInput)
        self.setWindowTitle("YouCam Recording Area")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # A dock may cover the whole screen, including the panels.
        self.setAttribute(Qt.WidgetAttribute.WA_X11NetWmWindowTypeDock)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._selection = Rect(0, 0, 0, 0)

    @property
    def selection(self):
        return self._selection

    @selection.setter
    def selection(self, rect):
        self._selection = rect
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        shade = QColor(0, 0, 0, 102)
        hole = to_qrect(self._selection)
        border = hole.adjusted(-1, -1, 1, 1)
        width, height = self.width(), self.height()
        # Dim four strips around the border, then draw the 1 point border.
        for x, y, w, h in [(0, 0, width, border.y()),
                           (0, border.y() + border.height(), width, height - border.y() - border.height()),
                           (0, border.y(), border.x(), border.height()),
                           (border.x() + border.width(), border.y(),
                            width - border.x() - border.width(), border.height())]:
            if w > 0 and h > 0:
                painter.fillRect(x, y, w, h, shade)
        white = QColor(255, 255, 255, 230)
        for x, y, w, h in [(border.x(), border.y(), border.width(), 1),
                           (border.x(), hole.y() + hole.height(), border.width(), 1),
                           (border.x(), hole.y(), 1, hole.height()),
                           (hole.x() + hole.width(), hole.y(), 1, hole.height())]:
            painter.fillRect(x, y, w, h, white)


class HandleWindow(QWidget):
    def __init__(self, corner, on_drag):
        super().__init__(None, PASSIVE)
        self.setWindowTitle(f"YouCam Recording Area — {corner.value}")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # Stays reachable at screen edges, above panels.
        self.setAttribute(Qt.WidgetAttribute.WA_X11NetWmWindowTypeNotification)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip("Drag to resize the recording area")
        self.setAccessibleName(f"{corner.value} recording area corner")
        self.setFixedSize(HANDLE, HANDLE)
        self._on_drag = on_drag
        self._grab = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor("white"))
        painter.setPen(QPen(QColor(0, 0, 0, 178), 1.5))
        painter.drawEllipse(QRectF(6, 6, HANDLE - 12, HANDLE - 12))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._grab = event.position() - QPointF(HANDLE / 2, HANDLE / 2)

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            point = event.globalPosition() - self._grab
            self._on_drag((point.x(), point.y()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.cancel_drag()

    def cancel_drag(self):
        self._grab = None


class AreaOverlay:
    def __init__(self):
        self.shade = None
        self.handles = {}
        self._target = None
        self._screen = None
        self._editable = True
        self.on_change = lambda target: None
        self.on_shown = lambda: None

    @property
    def editable(self):
        return self._editable

    @editable.setter
    def editable(self, editable):
        if editable != self._editable:
            self._editable = editable
            self._update_handles()

    def show(self, target, screen):
        self._target, self._screen = target, screen
        if self.shade is None:
            self.shade = ShadeWindow()
        if not self.handles:
            for corner in Corner:
                self.handles[corner] = HandleWindow(
                    corner, lambda point, corner=corner: self._resize(corner, point))
        self._place()
        self.shade.show()
        self._update_handles()
        self.on_shown()

    def _selection(self):
        origin = self._screen.geometry
        return self._target.rect.translated(origin.x, origin.y)

    def _place(self):
        origin = self._screen.geometry
        self.shade.setGeometry(to_qrect(origin))
        self.shade.selection = self._target.rect
        selection = self._selection()
        for corner, handle in self.handles.items():
            x, y = corner.point(selection)
            handle.move(round(x - HANDLE / 2), round(y - HANDLE / 2))

    def _update_handles(self):
        for handle in self.handles.values():
            if self._editable:
                handle.show()
                handle.raise_()
            else:
                handle.cancel_drag()
                handle.hide()

    def _resize(self, corner, point):
        if not self._editable or self._target is None:
            return
        screen = self._screen
        rect = corner.resized(self._selection(), point, screen.geometry, screen.scale)
        updated = RecordingTarget.region(screen, rect)
        if updated.rect == self._target.rect:
            return
        self._target = updated
        self._place()
        self.on_change(updated)

    def hide(self):
        for handle in self.handles.values():
            handle.cancel_drag()
            handle.hide()
            handle.deleteLater()
        self.handles = {}
        if self.shade is not None:
            self.shade.hide()
            self.shade.deleteLater()
            self.shade = None
        self._target = self._screen = None
