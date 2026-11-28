from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap, QPolygonF


def app_pixmap(size=256):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 256, size / 256)
    painter.setPen(Qt.PenStyle.NoPen)
    gradient = QLinearGradient(0, 0, 256, 256)
    gradient.setColorAt(0, QColor(60, 66, 82))
    gradient.setColorAt(1, QColor(18, 20, 26))
    painter.setBrush(gradient)
    painter.drawEllipse(QRectF(8, 8, 240, 240))
    painter.setBrush(QColor("white"))
    painter.drawRoundedRect(QRectF(58, 88, 104, 80), 16, 16)
    painter.drawPolygon(QPolygonF([QPointF(168, 118), QPointF(204, 94),
                                   QPointF(204, 162), QPointF(168, 138)]))
    painter.setBrush(QColor(255, 69, 58))
    painter.drawEllipse(QRectF(72, 102, 24, 24))
    painter.end()
    return pixmap


def app_icon():
    return QIcon(app_pixmap())
