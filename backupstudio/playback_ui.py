"""Editable preview speed with wheel and middle-button shortcuts."""

from decimal import Decimal
import re

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit

from .audio import NORMAL_SPEED, MAX_SPEED, MIN_SPEED, clamp_playback_speed
from .i18n import tr


SPEED_INPUT = re.compile(r'[0-9]*(?:\.[0-9]{0,2})?')


def speed_text(speed):
    if speed == NORMAL_SPEED:
        return '1.0'
    return f'{speed / NORMAL_SPEED:.2f}'.rstrip('0').rstrip('.')


class SpeedValidator(QValidator):
    def validate(self, text, position):
        numeric = text.replace('。', '.')
        if SPEED_INPUT.fullmatch(numeric):
            return QValidator.State.Acceptable, numeric, position
        return QValidator.State.Invalid, text, position


class PlaybackSpeedBox(QComboBox):
    speed_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.speed = NORMAL_SPEED
        self.wheel_remainder = 0
        self.wheel_precision = 10
        self.setEditable(True)
        editor = QLineEdit(self)
        editor.setAccessibleName(tr('倍速'))
        prefix = QLabel('x', editor)
        prefix.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_layout = QHBoxLayout(editor)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.addWidget(prefix, 0, Qt.AlignmentFlag.AlignVCenter)
        text_layout.addStretch()
        editor.setTextMargins(prefix.sizeHint().width() + 2, 0, 0, 0)
        editor.setValidator(SpeedValidator(editor))
        self.setLineEdit(editor)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setCompleter(None)
        self.setMinimumContentsLength(6)
        self.setAccessibleName(tr('倍速'))
        self.setToolTip(tr('滚轮调整 0.1×，按住 Shift 调整 0.01×，中键恢复 x1.0。'))
        for speed in (50, 75, 90, 100, 110, 125, 200):
            self.addItem(f'x{speed_text(speed)}', speed)
        self.addItem(tr('自定义'))
        self.set_speed(NORMAL_SPEED)
        self.activated.connect(self.choose_speed)
        self.lineEdit().textEdited.connect(self.apply_text)
        self.lineEdit().editingFinished.connect(self.commit_text)
        self.lineEdit().installEventFilter(self)

    def apply_speed(self, speed):
        speed = clamp_playback_speed(speed)
        if speed != self.speed:
            self.speed = speed
            self.speed_changed.emit(speed)

    def set_speed(self, speed, *, text=None):
        self.apply_speed(speed)
        with QSignalBlocker(self):
            self.setCurrentIndex(self.findData(self.speed))
            self.setEditText(speed_text(self.speed) if text is None else text)

    def choose_speed(self, index):
        speed = self.itemData(index)
        if speed is None:
            self.setEditText(speed_text(self.speed))
            self.lineEdit().setFocus()
            self.lineEdit().selectAll()
            return
        self.set_speed(speed)

    @staticmethod
    def parse_speed(text):
        if text not in ('', '.') and SPEED_INPUT.fullmatch(text):
            return int(min(Decimal(text) * NORMAL_SPEED, MAX_SPEED + 1))
        return None

    def apply_text(self, text):
        speed = self.parse_speed(text)
        if speed is not None:
            self.apply_speed(speed)

    def commit_text(self):
        text = self.lineEdit().text()
        speed = self.parse_speed(text)
        if speed is None:
            self.set_speed(self.speed)
        else:
            self.set_speed(speed, text=text if MIN_SPEED <= speed <= MAX_SPEED else None)

    def wheelEvent(self, event):
        step = 1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 10
        if self.wheel_precision != step:
            self.wheel_precision, self.wheel_remainder = step, 0
        delta = event.angleDelta().y()
        if delta:
            self.wheel_remainder += delta
            steps = int(self.wheel_remainder / 120)
            self.wheel_remainder -= steps * 120
            if steps:
                self.set_speed(self.speed + steps * step)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.wheel_remainder = 0
            self.set_speed(NORMAL_SPEED)
            event.accept()
            return
        super().mousePressEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel:
            self.wheelEvent(event)
            return True
        if (event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.MiddleButton):
            self.mousePressEvent(event)
            return True
        return super().eventFilter(watched, event)

