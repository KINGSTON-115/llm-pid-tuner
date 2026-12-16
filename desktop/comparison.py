"""Side-by-side, offline experiment review for the native workbench."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QThread
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QGridLayout, QHBoxLayout,
    QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from desktop.controls import QComboBox
from core.controller_catalog import TEMPLATE_IDS, template
from core.controller_formula import ControllerFormula
from desktop.experiments import ImportProblem, examples, read_runs, thermal_run
from desktop.i18n import t
from desktop.theme import PALETTES
from desktop.widgets import card, label


def _number(value):
    if isinstance(value, int):
        return str(value)
    return "—" if value is None else f"{value:.4g}"


def _caption(run):
    name = f"#{run.index}"
    if run.round_number:
        name += "  ·  " + t("lab_round", index=run.round_number[:20])
    return f"{name}  ·  {run.source}"


def _parameters(run):
    return "    ".join(f"{k}={v:.5g}" for k, v in run.parameters.items()) or t("lab_unknown")


class Overlay(QWidget):
    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.runs = []
        self.setMinimumHeight(165)
        self.setAccessibleName(t("compare"))

    def paintEvent(self, event):
        if not self.runs:
            return
        c = self.colors
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(75, 11, self.width() - 106, self.height() - 39)
        duration = max(run.duration for run in self.runs) or 1.0
        values = [run.target for run in self.runs] + [y for run in self.runs for _, y in run.trace]
        low, high = min(values), max(values)
        pad = (high - low) * .09 if high != low else max(1., abs(low) * .05)
        low, high = low - pad, high + pad

        def point(time, value):
            return QPointF(area.left() + area.width() * (time / duration),
                           area.bottom() - area.height() * ((value - low) / (high - low)))

        for n in range(5):
            y = area.bottom() - n * area.height() / 4
            x = area.left() + n * area.width() / 4
            painter.setPen(QColor(c.grid))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.setPen(QColor(c.muted))
            painter.drawText(QRectF(0, y - 10, 66, 20), Qt.AlignRight | Qt.AlignVCenter,
                             f"{low + (high - low) * n / 4:.4g}")
            painter.drawText(QRectF(x - 40, area.bottom() + 6, 80, 20), Qt.AlignCenter,
                             f"{duration * n / 4:.3g} s")
        for run, color in zip(self.runs, (c.accent, c.output)):
            painter.setPen(QPen(QColor(color), 1.3, Qt.DashLine))
            painter.drawLine(point(0, run.target), point(run.duration, run.target))
            painter.setPen(QPen(QColor(color), 2.4))
            path = QPainterPath(point(*run.trace[0]))
            for xy in run.trace[1:]:
                path.lineTo(point(*xy))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
            painter.setBrush(QColor(color))
            painter.drawEllipse(point(*run.trace[-1]), 2, 2)
        painter.end()


class ReadFile(QThread):
    def __init__(self, parent, path, source, only_b):
        super().__init__(parent)
        self.path, self.source, self.only_b = path, source, only_b
        self.error = None

    def run(self):
        try:
            self.runs = read_runs(self.path, self.source)
        except ImportProblem as exc:
            self.error = exc


class ComparisonDialog(QDialog):
    columns = ("lab_count", "lab_initial", "lab_target", "lab_duration", "lab_mae",
               "lab_tail", "lab_peak", "lab_settling")

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(t("compare"))
        self.resize(950, 660)
        self.colors = c = PALETTES[parent.preferences.resolved_theme]
        self.archive = parent.archive
        self.target = parent.setpoint.value()
        self.reader = None
        self._closing = False
        self._demo = False
        self.sources = [[], []]
        self.choices, self.params, self.cells = [], [], []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        bar = QHBoxLayout()
        bar.addWidget(label(t("compare"), "section"))
        bar.addStretch()
        self.actions = []
        for key, action in (("lab_demo", self.demo), ("lab_current", self.current),
                            ("lab_import", lambda: self.browse(False)), ("lab_add", lambda: self.browse(True)),
                            ("law_compare", self.controllers), ("law_replay", self.replay)):
            button = QPushButton(t(key))
            button.clicked.connect(action)
            button.setAutoDefault(False)
            if key == "lab_import":
                button.setObjectName("primary")
            bar.addWidget(button)
            self.actions.append(button)
        layout.addLayout(bar)
        layout.addWidget(label(t("lab_format_hint"), "muted", True))
        frame, content = card()
        layout.addWidget(frame, 1)
        pairs = QGridLayout()
        pairs.setHorizontalSpacing(12)
        for i, color in enumerate((c.accent, c.output)):
            marker = label("AB"[i], "section")
            marker.setStyleSheet(f"color: {color};")
            choice = QComboBox()
            choice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            choice.setAccessibleName(t("lab_segment", slot="AB"[i]))
            choice.currentIndexChanged.connect(self.refresh)
            self.choices.append(choice)
            params = label("", "muted")
            params.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.params.append(params)
            pairs.addWidget(marker, 0, 2*i)
            pairs.addWidget(choice, 0, 2*i+1)
            pairs.addWidget(params, 1, 2*i+1)
            pairs.setColumnStretch(2*i+1, 1)
        content.addLayout(pairs)
        self.demo_controls = QWidget()
        controls = QHBoxLayout(self.demo_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(label(t("lab_try_ki")))
        self.integral = QSlider(Qt.Horizontal)
        self.integral.setAccessibleName(t("lab_try_ki"))
        self.integral.setRange(0, 60)
        self.integral.setPageStep(5)
        self.integral.setStyleSheet(f"""
            QSlider::groove:horizontal {{background: {c.grid}; height: 5px; border-radius: 2px;}}
            QSlider::sub-page:horizontal {{background: {c.output}; border-radius: 2px;}}
            QSlider::handle:horizontal {{background: {c.output}; width: 14px; margin: -5px 0; border-radius: 7px;}}
        """)
        self.integral.valueChanged.connect(self._simulate)
        controls.addWidget(self.integral, 1)
        self.ki_value = label("", "section")
        self.ki_value.setStyleSheet(f"color: {c.output};")
        controls.addWidget(self.ki_value)
        content.addWidget(self.demo_controls)
        self.plot = Overlay(c)
        content.addWidget(self.plot, 1)
        content.addWidget(label(t("lab_basis"), "muted", True))
        grid = QGridLayout()
        grid.setVerticalSpacing(10)
        for j, key in enumerate(self.columns, 1):
            grid.addWidget(label(t(key), "muted"), 0, j, Qt.AlignCenter)
            grid.setColumnStretch(j, 1)
        for i, color in enumerate((c.accent, c.output), 1):
            cells = []
            for j in range(len(self.columns) + 1):
                cell = label("", "section")
                cell.setStyleSheet(f"color: {color};")
                grid.addWidget(cell, i, j, Qt.AlignCenter)
                cells.append(cell)
            self.cells.append(cells)
        content.addLayout(grid)
        self.note = label("", "", True)
        layout.addWidget(self.note)
        footer = QHBoxLayout()
        self.status = label("", "muted", True)
        footer.addWidget(self.status, 1)
        self.copy_button = QPushButton(t("lab_copy"))
        self.copy_button.setAutoDefault(False)
        self.copy_button.clicked.connect(self.copy_result)
        footer.addWidget(self.copy_button)
        close = QPushButton(t("lab_close"))
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)
        self._busy(False)
        if self.archive.count:
            self.current()
        else:
            self.demo()

    def _busy(self, busy):
        self.integral.setEnabled(not busy)
        for button in self.actions:
            button.setEnabled(not busy)
        self.actions[1].setEnabled(not busy and bool(self.archive.count))
        self.actions[3].setEnabled(not busy and bool(self.sources[0]))
        self.actions[5].setEnabled(not busy and bool(self.archive.result.get("replay", {}).get("trials")))
        self.copy_button.setEnabled(not busy and bool(self.plot.runs))
        for choice in self.choices:
            choice.setEnabled(not busy and choice.count() > 0)

    def reject(self):
        if self.reader is not None:
            self._closing = True
            return  # Release the modal only after the bounded file read finishes.
        super().reject()

    def controllers(self):
        runs = []
        for name in TEMPLATE_IDS:
            formula = ControllerFormula(template(name))
            runs.append(thermal_run(t("law_" + name), len(runs)+1, self.target, formula.initial_parameters, formula))
        self._replace(runs)
        self.note.setText(t("law_compare_note"))

    def replay(self):
        report = self.archive.result["replay"]
        spec = self.archive.result.get("controller_formula")
        if spec:
            # The export describes bounds, not parameter initializers.
            spec = {**spec, "output_limits": list(spec["output_limits"]), "parameters": {k: {**p, "value": report["initial"][k]} for k, p in spec["parameters"].items()}}
        formula = ControllerFormula(spec) if spec else None
        runs = []
        for trial in report["trials"]:
            for title, key in (("law_before", "initial"), ("law_after", "final")):
                runs.append(thermal_run(f"{t(title)} · seed {trial['seed']}", len(runs)+1, report["target"],
                                        report[key], formula, trial["seed"]))
        self._replace(runs)
        self.choices[1].setCurrentIndex(1)

    def demo(self):
        with QSignalBlocker(self.integral):
            self.integral.setValue(10)
        self._simulate()

    def _simulate(self):
        # A fixed baseline and a single knob. No writes to workbench gains or config.
        integral = self.integral.value() / 100.
        self.ki_value.setText(f"{integral:.2f}")
        self._replace(examples(t("lab_demo"), integral), demo=True)

    def current(self):
        try:
            self.archive.handle.flush()
        except OSError:
            self.status.setText(t("lab_file"))
            return
        self.load(self.archive.path, source=t("lab_current"))

    def browse(self, only_b):
        path, _ = QFileDialog.getOpenFileName(self, t("lab_import"), "", "CSV (*.csv)",
                                              options=QFileDialog.Option.DontUseNativeDialog)
        if path:
            self.load(path, only_b=only_b)

    def load(self, path, source=None, only_b=False):
        if self.reader is not None:
            return
        self._busy(True)
        self.status.setText(t("lab_loading"))
        self.reader = ReadFile(self, path, source, only_b)
        self.reader.finished.connect(self._loaded)
        self.reader.start()

    def _loaded(self):
        reader, self.reader = self.reader, None
        reader.deleteLater()
        if self._closing:
            super().reject()
        elif reader.error:
            self.status.setText(t(reader.error.key, **reader.error.fields))
            self._busy(False)
        else:
            self._replace(reader.runs, only_b=reader.only_b)

    def _replace(self, runs, only_b=False, demo=False):
        self._demo = demo
        for i in ([1] if only_b else [0, 1]):
            choice = self.choices[i]
            self.sources[i] = runs
            with QSignalBlocker(choice):
                choice.clear()
                choice.addItems([_caption(run) for run in runs])
                choice.setPlaceholderText(t("lab_add"))
                if i:
                    choice.setCurrentIndex(len(runs)-1 if len(runs) > 1 or only_b else -1)
                else:
                    choice.setCurrentIndex(0)
        self.refresh()
        self._busy(False)

    def refresh(self):
        self.status.setText(t("lab_local"))
        self.plot.runs = []
        for i, choice in enumerate(self.choices):
            index = choice.currentIndex()
            run = self.sources[i][index] if index >= 0 else None
            text = _parameters(run) if run else "—"
            self.params[i].setText(self.fontMetrics().elidedText(text, Qt.ElideRight, max(300, self.width()//2 - 100)))
            if run:
                self.plot.runs.append(run)
                values = [run.samples, run.initial, run.target, run.duration]
                values += [run.metrics.get(k) for k in ("mae", "tail_mae", "overshoot_percent", "settling_time_s")]
            else:
                values = [None] * len(self.columns)
            for cell, value in zip(self.cells[i], ["AB"[i], *map(_number, values)]):
                cell.setText(value)
        self.demo_controls.setVisible(self._demo and [choice.currentIndex() for choice in self.choices] == [0, 1])
        self.plot.update()
        self.note.setText(t(self._note_key()))

    def _note_key(self):
        runs = self.plot.runs
        if any(run.samples < 2 for run in runs):
            return "lab_short"
        if len(runs) == 1:
            return "lab_single"
        a, b = runs
        if a is b:
            return "lab_same"
        if any(not math.isclose(x, y, abs_tol=1e-9) for x, y in
               [(a.initial, b.initial), (a.target, b.target), (a.duration, b.duration)]):
            return "lab_mismatch"
        if self._demo and a.index == 1:
            if not self.integral.value():
                return "lab_no_ki"
            if b.metrics["overshoot_percent"] > .1:
                return "lab_overshoot_note"
            return "lab_example_note"
        return "lab_caution"

    def copy_result(self):
        lines = [t("compare")]
        for key, run in zip("AB", self.plot.runs):
            lines.append(f"{key} · {_caption(run)} · {_parameters(run)}")
        lines.append("\t".join(["", *map(t, self.columns)]))
        for row in self.cells[:len(self.plot.runs)]:
            lines.append("\t".join(cell.text() for cell in row))
        lines.extend([t("lab_basis"), self.note.text()])
        QApplication.clipboard().setText("\n".join(lines))
        self.status.setText(t("lab_copied"))
