"""The floating camera: no frame, three shapes, drag to move, scroll to resize."""
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QRegion
from PyQt6.QtWidgets import QWidget

from ..geometry import CameraShape
from ..media.camera import CameraState
from . import FLOATING, popup

CORNER_RADIUS = 14


class CameraWindow(QWidget):
    def __init__(self):
        super().__init__(None, FLOATING)
        self.setWindowTitle("YouCam")       # the window policy matches this caption
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName("Camera overlay")
        self.setAccessibleDescription("Drag to move. Scroll to resize. Right-click for camera controls.")
        self._shape = CameraShape.CIRCLE
        self._mirrored = True
        self._state = CameraState()
        self._image = None
        self._press = None
        self.on_resize = lambda delta: None
        self.on_moved = lambda: None
        self.on_close = lambda: True        # may veto closing
        self.make_menu = None
        self._moved = QTimer(self, singleShot=True, interval=300)
        self._moved.timeout.connect(lambda: self.on_moved())

    @property
    def shape(self):
        return self._shape

    @shape.setter
    def shape(self, shape):
        self._shape = shape
        self._update_mask()
        self.update()

    @property
    def mirrored(self):
        return self._mirrored

    @mirrored.setter
    def mirrored(self, mirrored):
        self._mirrored = mirrored
        self.update()

    def set_state(self, state):
        self._state = state
        if state.kind != "running":
            self._image = None
        self.setAccessibleDescription(state.menu_title)
        self.update()

    def set_frame(self, frame):
        data, width, height = frame
        # copy() detaches the image from the temporary bytes.
        self._image = QImage(data, width, height, width * 4, QImage.Format.Format_RGB32).copy()
        self.update()

    def _path(self, inset):
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        path = QPainterPath()
        if self._shape is CameraShape.CIRCLE:
            path.addEllipse(rect)
        else:
            path.addRoundedRect(rect, CORNER_RADIUS, CORNER_RADIUS)
        return path

    def _update_mask(self):
        # Clicks outside the shape reach the windows underneath. The mask is a
        # pixel wider than the painted shape so that its edge stays smooth.
        self.setMask(QRegion(self._path(0).toFillPolygon().toPolygon()))

    def resizeEvent(self, event):
        self._update_mask()

    def moveEvent(self, event):
        self._moved.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing
                               | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setClipPath(self._path(1))
        painter.fillPath(self._path(1), QColor(23, 23, 23))
        message = self._state.message
        if message is None and self._image is not None:
            self._paint_frame(painter)
        elif message is not None:
            self._paint_message(painter, *message)

    def _paint_frame(self, painter):
        image, bounds = self._image, QRectF(self.rect())
        scale = max(bounds.width() / image.width(), bounds.height() / image.height())
        width, height = image.width() * scale, image.height() * scale
        target = QRectF((bounds.width() - width) / 2, (bounds.height() - height) / 2, width, height)
        if self._mirrored:
            painter.translate(bounds.width(), 0)
            painter.scale(-1, 1)
        painter.drawImage(target, image)

    def _paint_message(self, painter, title, detail):
        bounds = QRectF(self.rect())
        compact = bounds.height() < 160 or bounds.width() < 200
        width = bounds.width() * (0.72 if self._shape is CameraShape.CIRCLE else 0.86)
        left, middle = (bounds.width() - width) / 2, bounds.height() / 2
        font = QFont(self.font())
        font.setPixelSize(11 if compact else 15)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        wrap = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
        if compact:
            painter.drawText(QRectF(left, middle - 20, width, 40), wrap, title)
            return
        painter.drawText(QRectF(left, middle - 30, width, 36), wrap, title)
        font.setPixelSize(12)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255, 166))
        painter.drawText(QRectF(left, middle + 10, width, 52), wrap, detail)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._show_menu(event.globalPosition().toPoint())
            else:
                self._press = event.globalPosition()

    def mouseMoveEvent(self, event):
        # Hand the drag to the window manager once the pointer really moves.
        if self._press is not None and (event.globalPosition() - self._press).manhattanLength() > 3:
            self._press = None
            if self.windowHandle():
                self.windowHandle().startSystemMove()

    def mouseReleaseEvent(self, event):
        self._press = None

    def contextMenuEvent(self, event):
        self._show_menu(event.globalPos())

    def _show_menu(self, position: QPoint):
        if self.make_menu:
            popup(self, self.make_menu(), position)

    def wheelEvent(self, event):
        if event.phase() == Qt.ScrollPhase.ScrollMomentum:
            return
        pixels: QPointF = event.pixelDelta()
        delta = pixels.y() if not pixels.isNull() else event.angleDelta().y() / 120 * 8
        if delta:
            self.on_resize(delta)

    def closeEvent(self, event):
        if not self.on_close():
            event.ignore()
