"""Paint clear control affordances with the active Qt palette."""
from PySide6.QtCore import QPointF, QSignalBlocker, Qt
from PySide6.QtGui import QPainter, QPen, QPalette
from PySide6.QtWidgets import (
    QComboBox as QtComboBox, QDoubleSpinBox as QtDoubleSpinBox,
    QSlider, QSpinBox as QtSpinBox, QStyle, QStyleOptionSpinBox, QStyledItemDelegate,
)


def chevron(painter, center, up=False):
    x, y = center.x(), center.y()
    direction = -1 if up else 1
    painter.drawLine(QPointF(x - 3, y - direction), QPointF(x, y + 2 * direction))
    painter.drawLine(QPointF(x, y + 2 * direction), QPointF(x + 3, y - direction))


def arrow_painter(widget):
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    group = QPalette.ColorGroup.Active if widget.isEnabled() else QPalette.ColorGroup.Disabled
    painter.setPen(QPen(widget.palette().color(group, QPalette.ColorRole.Text), 1.3))
    return painter


class QComboBox(QtComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Qt's menu delegate takes text colors from the closed combo. Sidebar
        # combos stay dark even in light mode; paint rows with the view's theme.
        self.setItemDelegate(QStyledItemDelegate(self))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = arrow_painter(self)
        chevron(painter, QPointF(self.width() - 11, self.height() / 2))
        painter.end()


class _SpinArrows:
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = arrow_painter(self)
        for control, up in ((QStyle.SubControl.SC_SpinBoxUp, True), (QStyle.SubControl.SC_SpinBoxDown, False)):
            rect = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, control, self)
            chevron(painter, rect.center(), up)
        painter.end()


class QSpinBox(_SpinArrows, QtSpinBox):
    pass


class QDoubleSpinBox(_SpinArrows, QtDoubleSpinBox):
    pass


class GainSlider(QSlider):
    """Keep fine numeric input authoritative; dragging changes only the spin box."""
    def __init__(self, spin):
        super().__init__(Qt.Horizontal)
        self.setObjectName('gainSlider')
        self.setFixedHeight(16)
        self.setRange(0, 1000)
        self._initial_range = max(spin.value() * 5, spin.singleStep())
        self._upper = self._initial_range
        self.sync(spin.value())
        spin.valueChanged.connect(self.sync)
        self.valueChanged.connect(lambda value: spin.setValue(value * self._upper / self.maximum()))

    def sync(self, value, *, reset=False):
        # Manual entry may exceed the initial sliding range. Never clip it, or
        # resize a range under the pointer as it moves back towards zero.
        if reset:
            self._upper = self._initial_range
        self._upper = max(self._upper, value)
        with QSignalBlocker(self):
            self.setValue(round(value * self.maximum() / self._upper))

    def wheelEvent(self, event):
        event.ignore()  # Scrolling the settings panel must not retune a gain.
