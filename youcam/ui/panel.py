"""The optional recording panel, with the microphone gain slider and level meter."""
import time

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap, QPolygonF
from PyQt6.QtWidgets import QLabel, QPushButton, QSlider, QToolButton, QWidget

from ..core import AudioLevel, RecordingPhase as Phase
from . import FLOATING, popup

GREEN, YELLOW, RED = QColor(48, 209, 88), QColor(255, 214, 10), QColor(255, 69, 58)
SECONDARY = "color: rgba(255,255,255,150);"


def _restyle(widget, style):
    """Style sheets are expensive to apply; only do it when they change."""
    if widget.styleSheet() != style:
        widget.setStyleSheet(style)


class LevelMeter(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.level = AudioLevel()
        self._clip_until = 0.0
        self.setAccessibleName("Microphone input level")

    @property
    def clipping(self):
        return time.monotonic() < self._clip_until

    def set_level(self, level):
        self.level = level
        if level.clipped:
            self._clip_until = time.monotonic() + 1.5
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        segments = 40
        width = (self.width() - 42) / segments
        filled = int((min(0, self.level.decibels) + 60) / 60 * segments)
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(segments):
            threshold = -60 + (index + 1) * 60 / segments
            color = QColor(RED if threshold > -6 else YELLOW if threshold > -12 else GREEN)
            color.setAlphaF(1.0 if index < filled else 0.2)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(index * width, 3, max(1, width - 2), self.height() - 6), 1, 1)
        font = QFont("monospace")
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(RED if self.clipping else self.palette().windowText().color())
        text = "CLIP" if self.clipping else f"{self.level.decibels:.0f}"
        painter.drawText(QRectF(self.width() - 37, 0, 37, self.height()),
                         Qt.AlignmentFlag.AlignVCenter, text)


class AudioControls(QWidget):
    def __init__(self, audio, compact=False, parent=None):
        super().__init__(parent)
        self.audio = audio
        self.setFixedSize(300, 72 if compact else 110)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(-36, 12)
        self.slider.setAccessibleName("Microphone input gain in decibels")
        self.value = QLabel(self)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.source = QLabel(self)
        self.meter = LevelMeter(self)
        if compact:
            self.slider.setGeometry(12, 2, 214, 24)
            self.value.setGeometry(232, 5, 53, 18)
            self.meter.setGeometry(15, 29, 270, 18)
            self.source.setGeometry(15, 51, 270, 16)
        else:
            caption = QLabel("Input level", self)
            caption.setGeometry(14, 6, 140, 18)
            self.value.setGeometry(205, 6, 80, 18)
            self.slider.setGeometry(12, 28, 276, 24)
            self.meter.setGeometry(15, 56, 270, 21)
            self.source.setGeometry(15, 83, 270, 18)
        self.slider.valueChanged.connect(self._changed)
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def _changed(self, value):
        self.audio.set_gain(value)
        self.refresh()

    def showEvent(self, event):
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()

    def refresh(self):
        self.slider.blockSignals(True)
        self.slider.setValue(round(self.audio.gain_db))
        self.slider.blockSignals(False)
        self.slider.setEnabled(self.audio.has_audio)
        self.value.setText(f"{self.audio.gain_db:+.0f} dB")
        self.meter.set_level(self.audio.level)
        text = "Clipping — lower the input or microphone level" if self.meter.clipping else self.audio.status
        self.source.setText(self.source.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideMiddle, self.source.width()))
        self.source.setToolTip(text)
        _restyle(self.source, f"font-size: 10px; color: {RED.name()};" if self.meter.clipping
                 else "font-size: 10px;")


def _icon(kind, color):
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    if kind == "record":
        painter.drawEllipse(QRectF(9, 9, 30, 30))
    elif kind == "play":
        painter.drawPolygon(QPolygonF([QPointF(13, 8), QPointF(40, 24), QPointF(13, 40)]))
    elif kind == "pause":
        painter.drawRect(QRectF(12, 10, 8, 28))
        painter.drawRect(QRectF(28, 10, 8, 28))
    else:
        painter.drawRect(QRectF(11, 11, 26, 26))
    painter.end()
    icon = QIcon(pixmap)
    # Used as given when disabled, so the status circle can stay bright.
    icon.addPixmap(pixmap if kind == "record" and color.red() == 255 else _faded(pixmap),
                   QIcon.Mode.Disabled)
    return icon


def _faded(pixmap):
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setOpacity(0.35)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return result


STYLE = """
QWidget { color: white; font-size: 11px; }
QToolButton, QPushButton { background: rgba(255,255,255,28); border: none; border-radius: 6px; }
QToolButton:hover:enabled, QPushButton:hover:enabled { background: rgba(255,255,255,55); }
QPushButton { text-align: left; padding-left: 8px; }
QPushButton:disabled { color: rgba(255,255,255,100); }
QPushButton#close { background: transparent; text-align: center; padding: 0; color: rgba(255,255,255,150); }
"""


class RecordingControls(QWidget):
    def __init__(self, audio, parent=None):
        super().__init__(parent)
        self.setFixedSize(300, 156)
        self.setStyleSheet(STYLE)
        self.on_play = self.on_pause = self.on_stop = self.on_hide = lambda: None
        self.make_area_menu = None
        self.area_button = QPushButton("Area: Whole Screen ▾", self)
        self.area_button.setGeometry(10, 8, 254, 28)
        self.area_button.setAccessibleName("Recording area")
        self.area_button.clicked.connect(self._area_menu)
        self.close_button = QPushButton("✕", self)
        self.close_button.setObjectName("close")
        self.close_button.setGeometry(269, 11, 22, 22)
        self.close_button.setToolTip("Hide recording panel")
        self.close_button.setAccessibleName("Hide recording panel")
        self.close_button.clicked.connect(lambda: self.on_hide())
        self.play, self.pause, self.stop = (QToolButton(self) for _ in range(3))
        for index, (button, label, signal) in enumerate([
                (self.play, "Start recording", lambda: self.on_play()),
                (self.pause, "Pause recording", lambda: self.on_pause()),
                (self.stop, "Stop recording", lambda: self.on_stop())]):
            button.setGeometry(12 + 34 * index, 44, 30, 30)
            button.setIconSize(QSize(14, 14))
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(signal)
        self.pause.setIcon(_icon("pause", QColor("white")))
        self.stop.setIcon(_icon("stop", QColor("white")))
        self.status = QLabel("Ready to record", self)
        self.status.setGeometry(120, 50, 168, 18)
        self.audio_controls = AudioControls(audio, compact=True, parent=self)
        self.audio_controls.move(0, 79)
        self.update_state(Phase.IDLE, "Ready to record", "Whole Screen", False)

    def _area_menu(self):
        if self.make_area_menu:
            popup(self, self.make_area_menu(),
                  self.area_button.mapToGlobal(self.area_button.rect().bottomLeft()))

    def update_state(self, phase, status, area_name, selecting):
        title = f"{area_name} ▾"
        self.area_button.setText(title)
        self.area_button.setToolTip(f"{area_name} — " + (
            "Stop recording to change the area" if phase.busy else "Choose the recording area"))
        self.area_button.setEnabled(not phase.busy and not selecting)
        self.status.setText(self.status.fontMetrics().elidedText(
            status, Qt.TextElideMode.ElideMiddle, self.status.width()))
        self.status.setToolTip(status)
        color = (f"color: {RED.name()};" if phase is Phase.RECORDING
                 else "color: #ff9f0a;" if phase is Phase.PAUSED else SECONDARY)
        _restyle(self.status, color)
        self.play.setEnabled(phase in (Phase.IDLE, Phase.PAUSED) and not selecting)
        label = {Phase.IDLE: "Start recording", Phase.STARTING: "Starting recording",
                 Phase.RECORDING: "Recording", Phase.PAUSED: "Resume recording",
                 Phase.FINISHING: "Saving recording"}[phase]
        self.play.setToolTip(label)
        self.play.setAccessibleName(label)
        # The active circle is also a status indicator, kept bright while disabled.
        self.play.setIcon(_icon("play", QColor("white")) if phase is Phase.PAUSED else _icon(
            "record", QColor(255, 107, 115) if phase is Phase.RECORDING else QColor(209, 48, 59)))
        self.pause.setEnabled(phase is Phase.RECORDING)
        self.stop.setEnabled(phase in (Phase.STARTING, Phase.RECORDING, Phase.PAUSED))
        label = "Cancel recording" if phase is Phase.STARTING else "Stop recording"
        self.stop.setToolTip(label)
        self.stop.setAccessibleName(label)
        self.audio_controls.refresh()


class RecordingPanel(QWidget):
    def __init__(self, audio):
        super().__init__(None, FLOATING)
        self.setWindowTitle("YouCam Recording Controls")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.controls = RecordingControls(audio, self)
        self.setFixedSize(self.controls.size())
        self.make_menu = None
        self.on_close = lambda: True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 12, 12)
        painter.fillPath(path, QColor(31, 31, 31, 250))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def contextMenuEvent(self, event):
        if self.make_menu:
            popup(self, self.make_menu(), event.globalPos())

    def closeEvent(self, event):
        if not self.on_close():
            event.ignore()
