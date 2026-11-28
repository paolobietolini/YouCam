from PyQt6.QtCore import QRect, Qt

from ..geometry import Rect

# Frameless windows that float above ordinary ones.
FLOATING = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint


def popup(owner, menu, position):
    """Show a context menu, keeping it alive until the next one replaces it."""
    previous = getattr(owner, "_popup", None)
    if previous is not None:
        previous.close()
        previous.deleteLater()
    owner._popup = menu
    menu.popup(position)


def to_rect(qrect):
    return Rect(qrect.x(), qrect.y(), qrect.width(), qrect.height())


def to_qrect(rect):
    """Round the edges rather than the size, so adjacent edges stay put."""
    x, y = round(rect.x), round(rect.y)
    return QRect(x, y, round(rect.right) - x, round(rect.bottom) - y)
