"""Small native-painted widgets for the desktop workbench."""
from __future__ import annotations

from collections import deque
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget


from desktop.i18n import t
from desktop.theme import PALETTES, stylesheet

STYLE = stylesheet(PALETTES["light"])


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


def line_icon(kind: str, color: str) -> QIcon:
    """Native vector strokes, independent of platform symbol fonts."""
    pixmap = QPixmap(40, 40)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    path = QPainterPath()
    if kind in ("play", "resume"):
        path.moveTo(6, 4); path.lineTo(16, 10); path.lineTo(6, 16); path.closeSubpath()
    elif kind == "pause":
        path.moveTo(7, 5); path.lineTo(7, 15); path.moveTo(13, 5); path.lineTo(13, 15)
    elif kind == "stop":
        path.addRoundedRect(QRectF(5, 5, 10, 10), 2, 2)
    elif kind == "export":
        path.moveTo(10, 2); path.lineTo(10, 12); path.moveTo(6, 8); path.lineTo(10, 12); path.lineTo(14, 8)
        path.moveTo(3, 13); path.lineTo(3, 17); path.lineTo(17, 17); path.lineTo(17, 13)
    elif kind == "compare":
        path.moveTo(3, 14); path.cubicTo(7, 14, 6, 5, 12, 5); path.lineTo(17, 5)
        path.moveTo(3, 17); path.cubicTo(10, 17, 9, 10, 14, 10); path.lineTo(17, 10)
    elif kind == "history":
        for y in (5, 10, 15):
            path.moveTo(4, y); path.lineTo(5, y); path.moveTo(9, y); path.lineTo(17, y)
    elif kind == "logs":
        path.addRoundedRect(QRectF(2, 3, 16, 14), 2, 2)
        path.moveTo(5, 7); path.lineTo(8, 10); path.lineTo(5, 13)
        path.moveTo(11, 13); path.lineTo(15, 13)
    elif kind in ("expand", "shrink"):
        for x, dx in ((3, 1), (17, -1)):
            for y, dy in ((3, 1), (17, -1)):
                path.moveTo(x, y + 4 * dy)
                if kind == "expand":
                    path.lineTo(x, y)
                else:
                    path.lineTo(x + 4 * dx, y + 4 * dy)
                path.lineTo(x + 4 * dx, y)
    elif kind in ("down", "up"):
        y, direction = (8, 1) if kind == "down" else (12, -1)
        path.moveTo(5, y); path.lineTo(10, y + 5 * direction); path.lineTo(15, y)
    elif kind == "mae":
        for x, h in ((4, 6), (10, 13), (16, 9)):
            path.moveTo(x, 17); path.lineTo(x, 17 - h)
    elif kind == "overshoot":
        path.moveTo(2, 15); path.cubicTo(7, 15, 6, 3, 10, 3); path.cubicTo(13, 3, 12, 11, 18, 11)
        path.moveTo(2, 11); path.lineTo(6, 11)
    elif kind == "steady":
        path.moveTo(2, 6); path.lineTo(6, 14); path.lineTo(10, 8); path.lineTo(13, 10); path.lineTo(18, 10)
    elif kind == "settings":
        for x, y in ((5, 7), (10, 13), (15, 8)):
            path.moveTo(x, 3); path.lineTo(x, y - 2); path.addEllipse(QPointF(x, y), 2, 2)
            path.moveTo(x, y + 2); path.lineTo(x, 17)
    else:
        path.moveTo(2, 12); path.lineTo(5, 12); path.lineTo(8, 4); path.lineTo(12, 16); path.lineTo(15, 8); path.lineTo(18, 8)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class FitLabel(QLabel):
    """Keep long live values from moving the side panel or clipping adjacent cards."""
    def __init__(self, name):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):
        if self.fontMetrics().horizontalAdvance(self.text()) <= self.width():
            return super().paintEvent(event)
        painter = QPainter(self)
        font = self.font()
        if self.objectName() == "metric":
            while font.pixelSize() > 13 and painter.fontMetrics().horizontalAdvance(self.text()) > self.width():
                font.setPixelSize(font.pixelSize() - 1)
                painter.setFont(font)
        text = painter.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.end()

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)


class MetricCard(QFrame):
    def __init__(self, title: str, hint: str, kind="pv"):
        super().__init__()
        self.kind = kind
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 10)
        layout.setSpacing(2)
        heading = QHBoxLayout()
        self.title = FitLabel("muted")
        self.title.setText(title)
        self.icon = label("")
        heading.addWidget(self.title, 1)
        heading.addWidget(self.icon)
        layout.addLayout(heading)
        self.value = FitLabel("metric")
        self.value.setText("—")
        layout.addWidget(self.value)
        self.hint = FitLabel("metricHint")
        self.hint.setText(hint)
        layout.addWidget(self.hint)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.icon.setVisible(self.width() >= 164)

    def set_theme(self, colors):
        color = {"pv": colors.accent, "overshoot": colors.output}.get(self.kind, colors.target)
        self.icon.setPixmap(line_icon(self.kind, color).pixmap(18, 18))
        if self.kind == "pv":
            self.value.setStyleSheet(f"color: {color};")


def axis_scale(low, high, divisions):
    """Round outward to simple tick steps without hiding negative or tiny responses."""
    span = high - low
    if not span:
        span = max(1., abs(high) * .1)
    unit = 10 ** math.floor(math.log10(max(span / divisions, 1e-12)))
    step = next(factor * unit for factor in (1, 2, 2.5, 5, 10) if factor * unit >= span / divisions)
    start = math.floor((low - .04 * span) / step)
    end = math.ceil((high + .04 * span) / step)
    if low >= 0 and start < 0:
        start = 0
    if high <= 0 and end > 0 and low < 0:
        end = 0
    return start * step, end * step, end - start


class ResponsePlot(QWidget):
    """Two synchronized plots with bounded data, a time window and hover inspection."""
    def __init__(self):
        super().__init__()
        self.samples = deque(maxlen=6000)
        self.preview = []
        self.selected_round = None
        self.window_seconds = 0
        self.hover_x: float | None = None
        self.colors = PALETTES["light"]
        self.setMinimumSize(320, 176)
        self.setMouseTracking(True)
        self.retranslate()

    def retranslate(self):
        self.setAccessibleName(t("plot_accessible"))
        self.update()

    def set_theme(self, theme):
        self.colors = PALETTES[theme]
        self.update()

    def add_sample(self, sample: dict) -> bool:
        try:
            numeric = {k: float(sample[k]) for k in ("timestamp", "input", "setpoint", "pwm")}
        except (KeyError, ValueError, TypeError, OverflowError):
            return False
        if not all(math.isfinite(v) and abs(v) <= 1e15 for v in numeric.values()):
            return False
        if self.samples and numeric["timestamp"] < self.samples[-1]["timestamp"]:
            return False
        if self.preview:
            self.preview = []
        self.samples.append({**sample, **numeric})
        return True

    def visible_samples(self):
        samples = list(self.samples)
        if samples and self.window_seconds:
            cutoff = samples[-1]["timestamp"] - self.window_seconds * 1000
            samples = [s for s in samples if s["timestamp"] >= cutoff]
        return samples

    def clear(self) -> None:
        self.preview = []
        self.samples.clear()
        self.selected_round = None
        self.hover_x = None
        self.update()

    def mouseMoveEvent(self, event):
        self.hover_x = event.position().x()
        self.update()

    def leaveEvent(self, _event):
        self.hover_x = None
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint_rounds(self, painter, samples, top, bottom, xmin, xmax):
        if not samples or "round" not in samples[0]:
            return
        c = self.colors
        boundaries = []
        for sample in samples:
            if "round" not in sample:
                return
            if not boundaries or sample["round"] != boundaries[-1][0]:
                x = top.left() + (sample["timestamp"] / 1000 - xmin) * top.width() / (xmax - xmin)
                boundaries.append((sample["round"], x))
        for i, (number, x) in enumerate(boundaries):
            end = boundaries[i + 1][1] if i + 1 < len(boundaries) else top.right()
            selected = number == self.selected_round
            if selected:
                shade = QColor(c.accent)
                shade.setAlpha(32)
                for rect in (top, bottom):
                    painter.fillRect(QRectF(x, rect.top(), max(2., end - x), rect.height()), shade)
            if not selected and end - x < 50:
                continue
            color = c.accent if selected else c.muted
            painter.setPen(QColor(color))
            painter.drawText(QRectF(x, 0, max(44., end - x), 15), Qt.AlignmentFlag.AlignCenter, f"R{number}")
            if i:
                painter.setPen(QPen(QColor(c.target), 1, Qt.PenStyle.DashLine))
                for rect in (top, bottom):
                    painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

    def _paint(self, painter):
        c = self.colors
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont("Microsoft YaHei UI", 9))
        width, height = self.width(), self.height()
        bottom_height = max(30, (height - 62) * .26)
        bottom = QRectF(57, height - bottom_height - 26, width - 82, bottom_height)
        top = QRectF(57, 16, width - 82, bottom.top() - 48)
        samples = self.preview or self.visible_samples()
        xmin = samples[0]["timestamp"] / 1000 if samples and not self.preview else 0
        xmax = samples[-1]["timestamp"] / 1000 if samples else 60
        # Align a run starting one control tick after t=0 to a zero-based axis.
        if 0 < xmin <= 1 and not self.window_seconds:
            xmin = 0
        xmax = max(xmin + 1, xmax)
        values = [s[k] for s in samples for k in ("input", "setpoint")] or [0, 200]
        outputs = [s["pwm"] for s in samples] or [0, 255]
        ymin, ymax, yticks = axis_scale(min(values), max(values), 4 if top.height() > 125 else 3)
        umin, umax, uticks = axis_scale(min(0., min(outputs)), max(0., max(outputs)), 4)
        time_ticks = 6 if top.width() >= 390 else 4
        for rect, vmin, vmax, ticks in ((top, ymin, ymax, yticks), (bottom, umin, umax, uticks)):
            stride = max(1, math.ceil(18 * ticks / rect.height()))
            for i in range(ticks + 1):
                y = rect.bottom() - rect.height() * i / ticks
                if i not in (0, ticks) and (i % stride or rect.top() + 16 > y):
                    continue
                painter.setPen(QPen(QColor(c.grid), 1))
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                painter.setPen(QColor(c.muted))
                value = vmin + (vmax - vmin) * i / ticks
                painter.drawText(QRectF(0, y - 9, 49, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 f"{value:.4g}")
            for i in range(time_ticks + 1):
                x = rect.left() + rect.width() * i / time_ticks
                painter.setPen(QPen(QColor(c.grid), 1, Qt.PenStyle.DotLine))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        painter.setPen(QColor(c.muted))
        for i in range(time_ticks + 1):
            x = bottom.left() + bottom.width() * i / time_ticks
            time_s = xmin + (xmax - xmin) * i / time_ticks
            painter.drawText(QRectF(x - 32, bottom.bottom() + 5, 64, 20), Qt.AlignmentFlag.AlignCenter,
                             f"{time_s:.2f}".rstrip("0").rstrip(".") + " s")
        painter.setPen(QColor(c.output))
        painter.drawText(QPointF(bottom.left(), bottom.top() - 9), t("control_output"))
        if not samples:
            painter.setPen(QColor(c.muted))
            painter.drawText(top, Qt.AlignmentFlag.AlignCenter, t("plot_empty"))
            return

        self._paint_rounds(painter, samples, top, bottom, xmin, xmax)

        def point(sample, key, rect, lo, hi):
            return QPointF(rect.left() + (sample["timestamp"] / 1000 - xmin) / (xmax - xmin) * rect.width(),
                           rect.bottom() - (sample[key] - lo) / (hi - lo) * rect.height())

        for key, color, rect, lo, hi in (("pwm", c.output, bottom, umin, umax),
                                        ("setpoint", c.target, top, ymin, ymax),
                                        ("input", c.accent, top, ymin, ymax)):
            path = QPainterPath()
            path.moveTo(point(samples[0], key, rect, lo, hi))
            for sample in samples[1:]:
                path.lineTo(point(sample, key, rect, lo, hi))
            painter.save()
            painter.setClipRect(rect.adjusted(-1, -1, 1, 1))
            if key == "input":
                area = QPainterPath(path)
                area.lineTo(point(samples[-1], key, rect, lo, hi).x(), rect.bottom())
                area.lineTo(point(samples[0], key, rect, lo, hi).x(), rect.bottom())
                area.closeSubpath()
                gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
                start = QColor(color); start.setAlpha(42)
                end = QColor(color); end.setAlpha(2)
                gradient.setColorAt(0, start); gradient.setColorAt(1, end)
                painter.fillPath(area, gradient)
            pen = QPen(QColor(color), 2.3 if key == "input" else 1.6)
            if key == "setpoint":
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawPath(path)
            if key != "setpoint" or len(samples) == 1:
                painter.setClipping(False)
                painter.setBrush(QColor(color))
                painter.drawEllipse(point(samples[-1], key, rect, lo, hi), 2.1, 2.1)
            painter.restore()
        if self.hover_x is not None and top.left() <= self.hover_x <= top.right():
            target = xmin + (self.hover_x - top.left()) / top.width() * (xmax - xmin)
            sample = min(samples, key=lambda s: abs(s["timestamp"] / 1000 - target))
            p = point(sample, "input", top, ymin, ymax)
            painter.setPen(QPen(QColor(c.target), 1, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(p.x(), top.top()), QPointF(p.x(), bottom.bottom()))
            painter.setPen(QPen(QColor(c.accent), 2))
            painter.setBrush(QColor(c.surface))
            painter.drawEllipse(p, 4, 4)
            painter.setPen(QPen(QColor(c.output), 2))
            painter.drawEllipse(point(sample, "pwm", bottom, umin, umax), 3, 3)
            # Put both synchronized readings next to the cursor, away from the selected point.
            rows = [(f"{sample['timestamp'] / 1000:.2f} s", c.text),
                    (f"PV    {sample['input']:.5g}", c.accent),
                    (f"SP    {sample['setpoint']:.5g}", c.muted),
                    (f"OUT  {sample['pwm']:.5g}", c.output)]
            if "round" in sample:
                rows[0] = (f"R{sample['round']}   ·   " + rows[0][0], c.text)
            w = max(painter.fontMetrics().horizontalAdvance(text) for text, _ in rows) + 24
            x = p.x() + 13 if p.x() + 13 + w <= width else p.x() - 13 - w
            box = QRectF(max(0., x), top.top(), w, 94)
            painter.setPen(QColor(c.border))
            painter.drawRoundedRect(box, 7, 7)
            for i, (text, color) in enumerate(rows):
                painter.setPen(QColor(color))
                painter.drawText(QPointF(box.left() + 12, box.top() + 19 + i * 21), text)
