"""Native desktop workbench for the shared PID tuning engine."""
from __future__ import annotations

from datetime import datetime
from collections import deque
import math
from queue import Empty
import time

from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QHeaderView, QMainWindow, QMenu,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.controller_catalog import TEMPLATE_IDS, template
from core.controller_formula import ControllerFormula
from desktop.session import DesktopSession, RunOptions, SessionArchive
from desktop.settings import SettingsDialog, warning
from desktop.widgets import MetricCard, ResponsePlot, card, label, line_icon
from desktop.i18n import Bindings, t, token, runtime
from desktop.preferences import Preferences
from desktop.theme import PALETTES
from desktop.controls import GainSlider, QComboBox, QDoubleSpinBox, QSpinBox


def app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#0e7169"))
    painter.drawRoundedRect(1, 1, 62, 62, 14, 14)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor("#d5fff2"), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    path = QPainterPath()
    path.moveTo(8, 44)
    path.cubicTo(20, 44, 17, 14, 28, 17)
    path.cubicTo(39, 20, 31, 37, 42, 33)
    path.cubicTo(46, 31, 50, 30, 56, 30)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class Workbench(QMainWindow):
    def __init__(self, language=None):
        super().__init__()
        self.preferences = Preferences(self, language)
        self.copy = Bindings()
        self.copy.bind(self.setWindowTitle, "window")
        self.setWindowIcon(app_icon())
        self.resize(1440, 940)
        self.setMinimumSize(1060, 650)
        self.session: DesktopSession | None = None
        self.archive = SessionArchive()
        self.benchmark_report = None
        self._closing = False
        self._finished = False
        self._started_at = 0.
        self._round = 0
        self._last_phase = "ready"
        self._latest_pid = None
        self._last_sample = None
        self._analysis_event = {"type": "empty"}
        self._log_events = deque(maxlen=600)
        self._status = ("ready_hint", {})
        self._elapsed_seconds = 0
        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        shell.addWidget(self._sidebar())
        main = QWidget()
        content = QVBoxLayout(main)
        content.setContentsMargins(18, 14, 18, 12)
        content.setSpacing(12)
        shell.addWidget(main, 1)

        heading = QHBoxLayout()
        heading.setSpacing(14)
        heading.addWidget(self._label("title", "title"))
        self.badge = label("", "badge")
        heading.addWidget(self.badge)
        heading.addStretch()
        self.elapsed = label("", "muted")
        heading.addWidget(self.elapsed)
        self.export_button = self._button("export")
        export_menu = QMenu(self)
        for key, kind in (("csv", "csv"), ("json", "json")):
            action = export_menu.addAction("", lambda checked=False, fmt=kind: self.export(fmt))
            self.copy.bind(action.setText, key)
        self.export_button.setMenu(export_menu)
        self.export_button.setEnabled(False)
        heading.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignVCenter)
        content.addLayout(heading)

        # The controls span the full workspace height, independent of the plot/log split.
        middle = QSplitter(Qt.Orientation.Horizontal)
        middle.setChildrenCollapsible(False)
        middle.setHandleWidth(12)
        workspace = QWidget()
        left = QVBoxLayout(workspace)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)
        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        self.metric_cards = []
        for caption, hint in (("pv", "waiting"), ("mae", "round_hint"), ("overshoot", "overshoot_hint"), ("steady", "steady_hint")):
            widget = MetricCard("", "", caption)
            self.copy.bind(widget.title.setText, caption)
            self.copy.bind(widget.hint.setText, hint)
            self.metric_cards.append(widget)
            metrics.addWidget(widget, 1)
        left.addLayout(metrics)

        vertical = QSplitter(Qt.Orientation.Vertical)
        vertical.setChildrenCollapsible(False)
        vertical.setHandleWidth(12)
        chart_card, chart_layout = card()
        chart_layout.setContentsMargins(16, 12, 16, 12)
        chart_layout.setSpacing(8)
        chart_heading = QHBoxLayout()
        chart_heading.addWidget(self._label("response", "section"))
        chart_heading.addStretch()
        self.response_legend = self._label("actual", "muted")
        self.target_legend = self._label("target", "muted")
        chart_heading.addWidget(self.response_legend)
        chart_heading.addWidget(self.target_legend)
        self.range_select = QComboBox()
        self._choices(self.range_select, [("all_samples", 0), ("last_60", 60), ("last_120", 120)])
        self.range_select.currentIndexChanged.connect(self._range_changed)
        self.copy.bind(self.range_select.setAccessibleName, "time_range")
        chart_heading.addWidget(self.range_select)
        self.focus_chart = QPushButton()
        self.focus_chart.setCheckable(True)
        self.focus_chart.setFixedSize(34, 34)
        self.focus_chart.setShortcut("Ctrl+Shift+F")
        self.focus_chart.setObjectName("focusChart")
        self.focus_chart.toggled.connect(self._focus_chart)
        chart_heading.addWidget(self.focus_chart)
        chart_layout.addLayout(chart_heading)
        self.plot = ResponsePlot()
        chart_layout.addWidget(self.plot, 1)
        chart_footer = QHBoxLayout()
        self.sample_label = label("", "muted")
        chart_footer.addWidget(self.sample_label)
        chart_footer.addStretch()
        self.hover_hint = self._label("hover_hint", "muted")
        chart_footer.addWidget(self.hover_hint)
        chart_layout.addLayout(chart_footer)
        vertical.addWidget(chart_card)

        self.activity_card, activity_layout = card()
        activity_layout.setContentsMargins(12, 2, 12, 6)
        self.tabs = QTabWidget()
        self.analysis = QPlainTextEdit()
        self.analysis.setReadOnly(True)
        self.analysis.setMaximumBlockCount(600)
        self.table = QTableWidget(0, 6)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(33)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._select_round)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(600)
        for widget, key in ((self.analysis, "analysis"), (self.table, "history"), (self.logs, "logs")):
            index = self.tabs.addTab(widget, "")
            self.copy.bind(lambda text, i=index: self.tabs.setTabText(i, text), key)
            self.copy.bind(widget.setAccessibleName, key)
        self.tabs.currentChanged.connect(self._navigate)
        activity_layout.addWidget(self.tabs)
        vertical.addWidget(self.activity_card)
        vertical.setSizes([460, 172])
        vertical.setStretchFactor(0, 1)
        vertical.setStretchFactor(1, 0)
        left.addWidget(vertical, 1)
        middle.addWidget(workspace)
        middle.addWidget(self._controls())
        middle.setSizes([820, 326])
        middle.setStretchFactor(0, 1)
        middle.setStretchFactor(1, 0)
        content.addWidget(middle, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        self.progress.hide()
        content.addWidget(self.progress)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        for widget in (self.setpoint, *self.gains.values()):
            widget.valueChanged.connect(self._update_preview)
        self._mode_changed()
        self.preferences.language_changed.connect(self.retranslate)
        self.preferences.theme_changed.connect(self._theme_changed)
        self.retranslate()
        self._theme_changed(self.preferences.resolved_theme)

    def _label(self, key, name="", wrap=False):
        widget = label("", name, wrap)
        self.copy.bind(widget.setText, key)
        return widget

    def _button(self, key):
        widget = QPushButton()
        self.copy.bind(widget.setText, key)
        self.copy.bind(widget.setAccessibleName, key)
        return widget

    def _choices(self, combo, choices):
        for key, data in choices:
            index = combo.count()
            combo.addItem("", data)
            self.copy.bind(lambda text, c=combo, i=index: self._item_text(c, i, text), key)

    @staticmethod
    def _item_text(combo, index, text):
        with QSignalBlocker(combo):
            combo.setItemText(index, text)

    def _sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(178)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 20, 14, 18)
        layout.setSpacing(7)
        identity = QHBoxLayout()
        identity.setSpacing(8)
        symbol = label("")
        symbol.setPixmap(self.windowIcon().pixmap(38, 38))
        identity.addWidget(symbol)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        brand.addWidget(label("PID Lab", "brand"))
        brand.addWidget(label("LLM PID TUNER", "brandDetail"))
        identity.addLayout(brand, 1)
        layout.addLayout(identity)
        layout.addSpacing(14)
        layout.addWidget(self._label("workspace", "navCaption"))
        self.overview = self._button("overview")
        self.overview.setCheckable(True)
        self.overview.setChecked(True)
        self.history_nav = self._button("history")
        self.history_nav.setCheckable(True)
        self.overview.clicked.connect(lambda: self._navigate(0))
        self.history_nav.clicked.connect(lambda: self._navigate(1))
        layout.addWidget(self.overview)
        layout.addWidget(self.history_nav)
        self.logs_nav = self._button("logs")
        self.logs_nav.setCheckable(True)
        self.logs_nav.clicked.connect(lambda: self._navigate(2))
        layout.addWidget(self.logs_nav)
        self.compare_button = self._button("compare")
        self.compare_button.clicked.connect(self.compare_runs)
        layout.addWidget(self.compare_button)
        self.benchmark_button = self._button("benchmark")
        self.benchmark_button.clicked.connect(self.benchmark_models)
        layout.addWidget(self.benchmark_button)
        layout.addSpacing(6)
        layout.addWidget(self._label("preferences", "navCaption"))
        self.settings_button = self._button("connections")
        self.settings_button.clicked.connect(self.settings)
        layout.addWidget(self.settings_button)
        layout.addStretch()
        layout.addWidget(self._label("appearance"))
        self.theme_select = QComboBox()
        self._choices(self.theme_select, [("system", "system"), ("light", "light"), ("dark", "dark")])
        self.copy.bind(self.theme_select.setAccessibleName, "appearance")
        self.theme_select.setCurrentIndex(self.theme_select.findData(self.preferences.theme))
        self.theme_select.currentIndexChanged.connect(lambda: self._preference_changed("theme"))
        layout.addWidget(self.theme_select)
        layout.addWidget(self._label("language"))
        self.language_select = QComboBox()
        self.language_select.addItem("简体中文", "zh")
        self.language_select.addItem("English", "en")
        self.copy.bind(self.language_select.setAccessibleName, "language")
        self.language_select.setCurrentIndex(self.language_select.findData(self.preferences.language))
        self.language_select.currentIndexChanged.connect(lambda: self._preference_changed("language"))
        layout.addWidget(self.language_select)
        return sidebar

    def _controls(self):
        panel, layout = card()
        panel.setMinimumWidth(304)
        panel.setMaximumWidth(370)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(self._label("config", "section"))
        self.control_scroll = QScrollArea()
        self.control_scroll.setWidgetResizable(True)
        self.control_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("controlBody")
        form = QFormLayout(body)
        form.setContentsMargins(0, 2, 3, 2)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.control_scroll.setWidget(body)
        layout.addWidget(self.control_scroll, 1)
        self.mode = QComboBox()
        self._choices(self.mode, [("python", "python"), ("hardware", "hardware")])
        self.mode.addItem("MATLAB / Simulink", "simulink")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        form.addRow(self._label("environment"), self.mode)
        self.port = QComboBox()
        self.port.setEditable(True)
        self.copy.bind(self.port.setAccessibleName, "port")
        self.refresh_ports = self._button("refresh")
        self.refresh_ports.clicked.connect(self._refresh_ports)
        port_row = QHBoxLayout()
        port_row.addWidget(self.port, 1)
        port_row.addWidget(self.refresh_ports)
        self.port_container = QWidget()
        self.port_container.setLayout(port_row)
        port_row.setContentsMargins(0, 0, 0, 0)
        self.port_caption = self._label("port")
        form.addRow(self.port_caption, self.port_container)
        self._refresh_ports()
        self.probe_button = self._button("probe")
        self.probe_button.clicked.connect(self.check_port)
        form.addRow(self.probe_button)
        self.strategy = QComboBox()
        self._choices(self.strategy, [("offline", "offline"), ("ai", "ai")])
        self._python_strategy = self.strategy.currentIndex()
        self.strategy.currentIndexChanged.connect(self._strategy_changed)
        form.addRow(self._label("strategy"), self.strategy)
        self.mode_hint = label("", "hintBox", True)
        form.addRow(self.mode_hint)
        self.setpoint = QDoubleSpinBox()
        self.setpoint.setRange(-1000000, 1000000)
        self.setpoint.setDecimals(2)
        self.setpoint.setValue(200)
        self.copy.bind(self.setpoint.setAccessibleName, "target")
        form.addRow(self._label("sp"), self.setpoint)
        self.apply_setpoint = self._button("apply_sp")
        self.apply_setpoint.clicked.connect(self._setpoint_request)
        self.apply_setpoint.setEnabled(False)
        self.apply_setpoint.hide()
        form.addRow(self.apply_setpoint)
        self._presets = {}
        self._saved_formula = CONFIG.get("CONTROLLER_SPEC")
        self.law = QComboBox()
        self.copy.bind(self.law.setAccessibleName, "law_selector")
        self._choices(self.law, [("law_" + k, k) for k in (*TEMPLATE_IDS, "custom")])
        if self._saved_formula:
            self.law.setCurrentIndex(self.law.findData("custom"))
        self._last_law = self.law.currentIndex()
        self.law.currentIndexChanged.connect(self._law_changed)
        self.edit_parameters = self._button("law_edit")
        self.edit_parameters.clicked.connect(self._parameter_sheet)
        self.formula_button = QPushButton("JSON")
        self.copy.bind(self.formula_button.setToolTip, "formula_title")
        self.copy.bind(self.formula_button.setAccessibleName, "formula_title")
        self.formula_button.clicked.connect(self.edit_formula)
        law_row = QHBoxLayout()
        law_row.setSpacing(6)
        law_row.addWidget(self.law, 1)
        law_row.addWidget(self.edit_parameters)
        law_row.addWidget(self.formula_button)
        form.addRow(law_row)
        self.law_hint = label("", "muted", True)
        form.addRow(self.law_hint)
        self.gain_group = QWidget()
        gain_layout = QVBoxLayout(self.gain_group)
        gain_layout.setContentsMargins(0, 2, 0, 0)
        gain_layout.setSpacing(6)
        gain_heading = QHBoxLayout()
        gain_heading.addWidget(self._label("initial_gains", "subheading"))
        gain_heading.addStretch()
        self.reset_gains = self._button("reset_gains")
        self.reset_gains.setObjectName("link")
        self.reset_gains.clicked.connect(self._reset_gains)
        gain_heading.addWidget(self.reset_gains)
        gain_layout.addLayout(gain_heading)
        self.gains, self.gain_sliders = {}, {}
        gains_row = QHBoxLayout()
        gains_row.setSpacing(8)
        for gain, value in (("p", 1.), ("i", .1), ("d", .05)):
            col = QVBoxLayout()
            col.setSpacing(4)
            col.addWidget(label(f"K{gain}", "muted"))
            widget = QDoubleSpinBox()
            widget.setDecimals(4)
            widget.setRange(0, 5000 if gain == "p" else 500)
            widget.setValue(value)
            widget.setSingleStep(.1 if gain == "p" else .01)
            widget.setStyleSheet("QDoubleSpinBox { padding: 6px 4px; }")
            widget.setMinimumWidth(64)
            self.copy.bind(widget.setAccessibleName, "gain_accessible", gain=gain)
            self.gains[gain] = widget
            col.addWidget(widget)
            slider = self.gain_sliders[gain] = GainSlider(widget)
            self.copy.bind(slider.setAccessibleName, "gain_slider", gain=gain)
            col.addWidget(slider)
            gains_row.addLayout(col)
        gain_layout.addLayout(gains_row)
        form.addRow(self.gain_group)
        self.current_pid = label("", "hintBox", True)
        self.current_pid.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.current_pid.hide()
        form.addRow(self.current_pid)
        self.advanced_button = self._button("advanced")
        self.advanced_button.setCheckable(True)
        form.addRow(self.advanced_button)
        self.advanced = QWidget()
        advanced_form = QFormLayout(self.advanced)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.setSpacing(8)
        form.addRow(self.advanced)
        self.advanced.hide()
        self._advanced_manual = False
        self.advanced_button.toggled.connect(self._toggle_advanced)
        self.advanced_button.clicked.connect(self._remember_advanced)
        self.rounds = QSpinBox()
        self.rounds.setRange(1, 500)
        self.rounds.setValue(12)
        advanced_form.addRow(self._label("rounds"), self.rounds)
        self.samples = QSpinBox()
        self.samples.setRange(50, 5000)
        self.samples.setSingleStep(50)
        self.samples.setValue(100)
        advanced_form.addRow(self._label("batch"), self.samples)
        self.speed = QComboBox()
        for factor in (1, 5, 10, 25, 50):
            self.speed.addItem(f"{factor}×", factor)
        self.speed.setCurrentIndex(2)
        self.speed_caption = self._label("speed")
        advanced_form.addRow(self.speed_caption, self.speed)
        self.local_search = QCheckBox()
        self.copy.bind(self.local_search.setText, "local_search")
        self._screening = {"offline": bool(CONFIG.get("LOCAL_SEARCH_ENABLED", False)), "ai": True}
        self.local_search.setChecked(self._screening["offline"])
        self.local_search.clicked.connect(self._remember_screening)
        advanced_form.addRow(self.local_search)
        self.robust_search = QCheckBox()
        self.copy.bind(self.robust_search.setText, "robust_search")
        self.copy.bind(self.robust_search.setToolTip, "robust_tip")
        self.robust_search.toggled.connect(self._update_screening)
        advanced_form.addRow(self.robust_search)
        self.run_summary = label("", "muted", True)
        form.addRow(self.run_summary)
        self.rounds.valueChanged.connect(self._summarize_options)
        self.samples.valueChanged.connect(self._summarize_options)
        self.speed.currentIndexChanged.connect(self._summarize_options)
        self.robust_search.toggled.connect(self._summarize_options)
        self.start_button = self._button("start")
        self.start_button.setObjectName("primary")
        self.start_button.setMinimumHeight(40)
        self.start_button.clicked.connect(self.start_session)
        layout.addWidget(self.start_button)
        row = QHBoxLayout()
        self.pause_button = self._button("pause")
        self.pause_button.clicked.connect(self.pause)
        self.pause_button.setEnabled(False)
        self.stop_button = self._button("stop")
        self.stop_button.setObjectName("danger")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        row.addWidget(self.pause_button)
        row.addWidget(self.stop_button)
        layout.addLayout(row)
        return panel

    def _remember_advanced(self):
        self._advanced_manual = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_advanced_manual") and not self._advanced_manual and self.session is None:
            self.advanced_button.setChecked(self.height() >= 810)

    def _summarize_options(self):
        text = t("run_summary", rounds=self.rounds.value(), count=self.samples.value())
        if self.mode.currentData() == "python":
            text += "   ·   " + self.speed.currentText()
            if self.robust_search.isChecked():
                text += "\n" + t("robust_search")
        self.run_summary.setText(text)

    def _toggle_advanced(self, expanded):
        self.advanced.setVisible(expanded)
        self.run_summary.setVisible(not expanded)
        self._advanced_icon()
        if expanded:
            QTimer.singleShot(0, self._show_advanced)
        else:
            self.control_scroll.verticalScrollBar().setValue(0)

    def _show_advanced(self):
        if self.advanced.isVisible():
            self.control_scroll.ensureWidgetVisible(self.advanced, 0, 4)

    def _advanced_icon(self):
        kind = "up" if self.advanced_button.isChecked() else "down"
        self.advanced_button.setIcon(line_icon(kind, PALETTES[self.preferences.resolved_theme].muted))

    def _reset_gains(self):
        for key, value in (("p", 1.), ("i", .1), ("d", .05)):
            with QSignalBlocker(self.gains[key]):
                self.gains[key].setValue(value)
            self.gain_sliders[key].sync(value, reset=True)
        self._update_preview()

    def _focus_chart(self, enabled):
        self.activity_card.setVisible(not enabled)
        self._focus_icon()

    def _focus_icon(self):
        focused = self.focus_chart.isChecked()
        name = t("restore_chart" if focused else "focus_chart")
        self.focus_chart.setToolTip(name + "  (Ctrl+Shift+F)")
        self.focus_chart.setAccessibleName(name)
        c = PALETTES[self.preferences.resolved_theme]
        self.focus_chart.setIcon(line_icon("shrink" if focused else "expand", c.accent if focused else c.text))

    def _navigate(self, index):
        self.focus_chart.setChecked(False)
        self.tabs.setCurrentIndex(index)
        self.overview.setChecked(index == 0)
        self.history_nav.setChecked(index == 1)
        self.logs_nav.setChecked(index == 2)
        self._select_round()

    def _select_round(self):
        rows = self.table.selectionModel().selectedRows() if self.tabs.currentIndex() == 1 else []
        self.plot.selected_round = self.archive.metrics[rows[0].row()]["round"] if rows else None
        self.plot.update()
        self._render_counts()

    def _preference_changed(self, kind):
        combo = self.theme_select if kind == "theme" else self.language_select
        try:
            getattr(self.preferences, "set_" + kind)(combo.currentData())
        except (OSError, ValueError) as exc:
            with QSignalBlocker(combo):
                combo.setCurrentIndex(combo.findData(getattr(self.preferences, kind)))
            warning(self, t("save_error"), t("preference_error", error=self._safe_text(exc)))

    def _theme_changed(self, theme):
        c = PALETTES[theme]
        with QSignalBlocker(self.theme_select):
            self.theme_select.setCurrentIndex(self.theme_select.findData(self.preferences.theme))
        self.plot.set_theme(theme)
        self._focus_icon()
        self._advanced_icon()
        for metric in self.metric_cards:
            metric.set_theme(c)
        self.response_legend.setStyleSheet(f"color: {c.accent};")
        self.target_legend.setStyleSheet(f"color: {c.target};")
        self.response_legend.setText("● " + t("actual"))
        self.target_legend.setText("┄ " + t("target"))
        for button, icon, color in ((self.overview, "response", c.sidebar_text),
                                     (self.history_nav, "history", c.sidebar_text),
                                     (self.logs_nav, "logs", c.sidebar_text),
                                     (self.compare_button, "compare", c.sidebar_text),
                                     (self.benchmark_button, "mae", c.sidebar_text),
                                     (self.settings_button, "settings", c.sidebar_text),
                                     (self.start_button, "play", c.accent_text),
                                     (self.stop_button, "stop", c.danger),
                                     (self.export_button, "export", c.text)):
            button.setIcon(line_icon(icon, color))
            button.setIconSize(QSize(18, 18))
        self._render_badge()

    def _show_status(self, key, **values):
        self._status = (key, values)
        self._render_status()

    def _render_status(self):
        key, values = self._status
        if key == "runtime":
            message = runtime(values["message"])
        else:
            if key == "finished_hint":
                values = {"reason": token(values["reason"])}
            message = t(key, **values)
        if key == "finished_hint" and (note := self._verification_note()):
            message += "  ·  " + note
        self.statusBar().showMessage(message)

    def _render_badge(self):
        state = self._last_phase
        if self.session and not self._finished:
            if self.session.controller.should_stop:
                state = "stopping"
            elif self.session.controller.is_paused:
                state = "paused"
        self.badge.setText("●  " + (t("preview") if self.plot.preview else token(state)))
        self.badge.setProperty("state", state)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        paused = bool(self.session and self.session.controller.is_paused)
        self.pause_button.setText(t("resume" if paused else "pause"))
        self.pause_button.setAccessibleName(self.pause_button.text())
        c = PALETTES[self.preferences.resolved_theme]
        self.pause_button.setIcon(line_icon("resume" if paused else "pause", c.accent_text if self.session else c.text))

    def _render_counts(self):
        summary = t("samples", count=self.archive.count, round=self._round)
        if self.archive.count > 6000:
            summary += t("plot_limit")
        if self.plot.preview:
            summary = t("law_preview" if self._spec() else "preview_source")
        elif self.plot.selected_round is not None:
            selected = self.plot.selected_round
            visible = any(sample.get("round") == selected for sample in self.plot.visible_samples())
            summary = t("selected_round" if visible else "hidden_round", index=selected)
        self.sample_label.setText(summary)
        self.hover_hint.setVisible(self.archive.count <= 6000 and self.plot.selected_round is None)
        self.hover_hint.setText(t("select_hint" if self.tabs.currentIndex() == 1 and self._round else "hover_hint"))
        seconds = self._elapsed_seconds
        self.elapsed.setText(t("elapsed", time=f"{seconds // 60:02d}:{seconds % 60:02d}"))

    def _verification_note(self):
        result = self.archive.result
        if result.get("final_parameters") is not None:
            verified = result.get("final_parameters_verified")
        elif result.get("final_pid"):
            verified = result.get("final_pid_verified")
        else:
            return ""
        if result.get("replay"):
            cases = result["replay"].get("scenarios")
            if cases:
                summary = t("robust_summary", passed=sum(c["recommended"] for c in cases.values()))
                return summary if result["replay"]["recommended"] else summary + " · " + t("law_fail")
            verdict = t("law_pass" if result["replay"]["recommended"] else "law_fail")
            return t("law_verdict", status=verdict)
        return t("evaluated" if verified else "unevaluated")

    def _render_pid(self):
        formula_parameters = self.archive.result.get("final_parameters")
        note = self._verification_note()
        self.current_pid.setVisible(bool(self._last_sample or note))
        if note:
            note = "\n" + note
        if self._last_sample:
            self.metric_cards[0].hint.setText(t("error_hint", sp=self._last_sample["setpoint"], error=self._last_sample["error"]))
        if formula_parameters is None and self._last_sample:
            formula_parameters = self._last_sample.get("parameters")
        if formula_parameters is not None:
            self.current_pid.setText(t("formula_parameters", parameters="  ".join(f"{k}={v:.5g}" for k, v in formula_parameters.items())) + note)
            return
        final = self.archive.result.get("final_pid")
        pid = final or self._latest_pid
        if pid:
            text = "   ".join(f"K{k} {pid[k]:.4g}" for k in ("p", "i", "d"))
            secondary = self.archive.result.get("secondary_pid") if final else None
            if secondary is None and self._last_sample and "p2" in self._last_sample:
                secondary = {k: self._last_sample[k + "2"] for k in ("p", "i", "d")}
            if secondary:
                text += "\n" + t("controller2") + " · " + "  ".join(f"K{k} {secondary[k]:.4g}" for k in ("p", "i", "d"))
        else:
            text = t("waiting")
        self.current_pid.setText(t("final_pid" if final else "current_pid", pid=text) + note)

    def _decision_text(self, event):
        heading = t("decision", round=event["round"], action=token(event.get("action", "")))
        if event.get("source") in {"model", "local", "hold"}:
            heading += "  ·  " + t("law_source_" + event["source"])
        if event.get("changes"):
            heading += "  ·  " + "  ".join(f"{k}={v:.5g}" for k, v in event["changes"].items())
        # Only built-in offline/fallback summaries go through the known-copy translator.
        raw = event.get("analysis_summary", "")
        summary = runtime(raw) if event.get("fallback_used") else raw
        return heading, summary

    def _render_analysis(self):
        event = self._analysis_event
        kind = event["type"]
        if kind == "empty":
            mode = self.mode.currentData()
            if mode == "hardware":
                message = t("analysis_hardware")
            elif mode == "simulink":
                message = t("simulink_hint")
            elif self.plot.preview and self.strategy.currentData() == "offline":
                last = self.plot.preview[-1]
                message = t("preview_readout", target=last["setpoint"], pv=last["input"], error=last["error"]) + "\n\n" + (t("about_" + self.law.currentData()) if self._spec() else t("preview_guide"))
            elif self.strategy.currentData() == "ai":
                message = t("ai_hint", model=CONFIG.get("LLM_MODEL_NAME", ""))
            else:
                message = t("analysis_empty")
        elif kind == "replay":
            from desktop.parameters import replay_summary
            message = replay_summary(self.archive.result)
            last = event.get("last", {})
            if last.get("type") == "decision":
                heading, summary = self._decision_text(last)
                message += "\n\n" + heading + " · " + summary
        elif kind == "starting":
            message = t("starting_" + event["strategy"])
        elif kind == "decision":
            heading, summary = self._decision_text(event)
            notes = "\n".join(runtime(note) for note in event.get("guardrail_notes", []))
            message = heading + "\n\n" + summary + ("\n\n" + t("guardrails") + "\n" + notes if notes else "")
        elif kind == "rollback":
            message = runtime(event["reason"]) if event.get("reason") else t("rollback_text")
        elif kind == "error":
            message = t("run_error", error=runtime(event["message"]))
        else:
            message = event.get("message", "")[-40000:]
        self.analysis.setPlainText(message)

    def _log_text(self, event):
        if event["type"] == "decision":
            heading, summary = self._decision_text(event)
            return heading + " · " + summary
        message = runtime(event.get("message", ""))
        if event["type"] == "lifecycle":
            return f"{event['time']}  {token(event.get('phase', ''))} · {message}"
        return message

    def _append_log(self, event):
        self._log_events.append(event)
        self.logs.appendPlainText(self._log_text(event))

    def retranslate(self):
        self.copy.refresh()
        self._law_hint()
        with QSignalBlocker(self.language_select):
            self.language_select.setCurrentIndex(self.language_select.findData(self.preferences.language))
        self.plot.retranslate()
        self.table.setHorizontalHeaderLabels([t(key) for key in ("col_round", "col_mae", "col_steady", "col_overshoot", "col_status", "col_stable")])
        for row, metrics in enumerate(self.archive.metrics):
            self.table.item(row, 4).setText(token(metrics["status"]))
        scroll = self.logs.verticalScrollBar()
        position, at_end = scroll.value(), scroll.value() == scroll.maximum()
        self.logs.setPlainText("\n".join(self._log_text(event) for event in self._log_events))
        scroll.setValue(scroll.maximum() if at_end else position)
        self._summarize_options()
        self._render_analysis()
        self._render_pid()
        self._render_counts()
        self._render_status()
        self._update_mode_hint()
        self._theme_changed(self.preferences.resolved_theme)
        self._metric_labels()

    def _refresh_ports(self):
        current = self.port.currentText() or str(CONFIG.get("SERIAL_PORT", "DEMO"))
        self._port_error = ""
        self.port.setToolTip("")
        self.port.clear()
        self.port.addItem("DEMO")
        try:
            from serial.tools.list_ports import comports
            for port in comports():
                self.port.addItem(port.device)
        except Exception as exc:
            self._port_error = self._safe_text(exc)
            self.port.setToolTip(t("scan_error", error=self._port_error))
        self.port.setCurrentText(current if current != "AUTO" else "DEMO")

    def _remember_screening(self, enabled):
        self._screening[self.strategy.currentData()] = enabled

    def _strategy_changed(self):
        if not hasattr(self, "mode_hint"):
            return
        if self.mode.currentData() == "python":
            self._python_strategy = self.strategy.currentIndex()
            self._update_screening()
        self._update_mode_hint()

    def _update_screening(self):
        strategy = self.strategy.currentData()
        thermal = self.mode.currentData() == "python"
        self.robust_search.setVisible(thermal)
        self.robust_search.setEnabled(thermal and not self.session)
        required = thermal and (self.robust_search.isChecked() or (strategy == "offline" and bool(self._spec())))
        self.local_search.setChecked(required or self._screening[strategy])
        self.local_search.setEnabled(not required and thermal and not self.session)

    def _update_mode_hint(self):
        mode = self.mode.currentData()
        if mode == "hardware":
            text = t("hardware_hint")
        elif mode == "simulink":
            text = t("simulink_hint")
        else:
            text = t("offline_hint") if self.strategy.currentData() == "offline" else t("ai_hint", model=CONFIG.get("LLM_MODEL_NAME", ""))
        self.mode_hint.setText(text)
        if self._analysis_event["type"] == "empty":
            self._show_status({"hardware": "hardware_hint", "simulink": "simulink_hint"}.get(mode, "ready_hint"))
            self._render_analysis()
        if self._port_error:
            self.port.setToolTip(t("scan_error", error=self._port_error))

    def _mode_changed(self):
        if not hasattr(self, "mode_hint"):
            return
        mode = self.mode.currentData()
        self.port_caption.setVisible(mode == "hardware")
        self.port_container.setVisible(mode == "hardware")
        self.probe_button.setVisible(mode == "hardware")
        if CONFIG.get("CONTROLLER_SPEC") != self._saved_formula:
            self._sync_custom()
        self.law.setVisible(mode == "python")
        self.edit_parameters.setVisible(mode == "python")
        self._law_hint()
        self.gain_group.setVisible(mode == "python" and not self._spec())
        self._summarize_options()
        self._update_preview()
        self.speed_caption.setVisible(mode == "python")
        self.speed.setVisible(mode == "python")
        self.local_search.setVisible(mode == "python")
        self.speed.setEnabled(mode == "python")
        self.local_search.setEnabled(mode == "python")
        for widget in self.gains.values():
            widget.setEnabled(mode == "python" and not self._spec())
        self.strategy.setCurrentIndex(self._python_strategy if mode == "python" else 1)
        self.strategy.setEnabled(mode == "python")
        self._update_screening()
        self._update_mode_hint()

    def _metric_labels(self):
        pv, mae = self.metric_cards[:2]
        if self.plot.preview:
            pv.title.setText(t("preview_pv"))
            pv.hint.setText(f"SP  {self.setpoint.value():g}")
            mae.hint.setText(t("preview_mae"))
        else:
            pv.title.setText(t("pv"))
            if not self._last_sample:
                pv.hint.setText(t("waiting"))
            mae.hint.setText(t("round_hint"))

    def _update_preview(self):
        # A private, deterministic model run. Never enqueue events or touch the archive.
        if self.session or self._finished or self.archive.count:
            return
        self.plot.preview = []
        if self.mode.currentData() == "python":
            from desktop.preview import preview_response
            try:
                spec = self._spec()
                self.plot.preview, metrics = preview_response(
                    self.setpoint.value(), *(self.gains[k].value() for k in "pid"),
                    formula=ControllerFormula(spec) if spec else None,
                )
            except (ValueError, ArithmeticError, RecursionError) as exc:
                self.law_hint.setText(str(exc))
                self.law_hint.show()
        if self.plot.preview:
            self.metric_cards[0].value.setText(f"{self.plot.preview[-1]['input']:.2f}")
            self._set_round_metrics(metrics)
            if self.setpoint.value() <= 0:
                self.metric_cards[2].value.setText("—")
        else:
            for widget in self.metric_cards:
                widget.value.setText("—")
        self._metric_labels()
        self._render_analysis()
        self._render_badge()
        self._render_counts()
        self.plot.update()

    def _set_round_metrics(self, values):
        for metric, key in zip(self.metric_cards[1:], ("avg_error", "overshoot", "steady_state_error")):
            suffix = "%" if key == "overshoot" else ""
            metric.value.setText(f"{values[key]:.2f}{suffix}")

    def _range_changed(self):
        self.plot.window_seconds = self.range_select.currentData()
        self._render_counts()
        self.plot.update()

    def benchmark_models(self):
        if self.session is not None:
            return
        from desktop.benchmark_dialog import BenchmarkDialog
        dialog = BenchmarkDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def compare_runs(self):
        if self.session is not None:
            return
        from desktop.comparison import ComparisonDialog
        dialog = ComparisonDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def check_port(self):
        if self.session is not None:
            return
        port = self.port.currentText().strip()
        if not port or port.upper() == "AUTO":
            warning(self, t("check_run"), t("invalid_port"))
            return
        from desktop.telemetry import TelemetryDialog
        dialog = TelemetryDialog(self, port, int(CONFIG["BAUD_RATE"]), CONFIG["HARDWARE_PROFILE"])
        dialog.exec()
        dialog.deleteLater()

    def settings(self):
        if self.session and self.session.running:
            return
        old_port = CONFIG.get("SERIAL_PORT")
        dialog = SettingsDialog(self)
        dialog.exec()
        if old_port != CONFIG.get("SERIAL_PORT"):
            self.port.setCurrentText("")
            self._refresh_ports()
        dialog.deleteLater()
        self._strategy_changed()

    def _spec(self):
        name = self.law.currentData()
        if name == "custom" or self.mode.currentData() != "python":
            return CONFIG.get("CONTROLLER_SPEC") or None
        if name in self._presets:
            return self._presets[name]
        return None if name == "classic" else template(name)

    def _law_hint(self):
        spec = self._spec()
        thermal = self.mode.currentData() == "python"
        self.formula_button.setText("JSON" if thermal else t("formula_title"))
        self.law_hint.setVisible(bool(spec))
        if isinstance(spec, dict):
            fields = spec.get("parameters", {})
            if isinstance(fields, dict):
                values = [f"{k}={v.get('value', '?')}" + (" (" + t("law_locked") + ")" if v.get("locked") else "")
                          for k, v in fields.items() if isinstance(v, dict)]
                self.law_hint.setText(t("law_value") + " · " + "   ".join(values) if thermal else t("law_custom") + " · " + ", ".join(fields))
        self.law.setToolTip(t("about_" + self.law.currentData()))

    def _law_changed(self, index):
        if self.law.currentData() == "custom" and not CONFIG.get("CONTROLLER_SPEC"):
            with QSignalBlocker(self.law):
                self.law.setCurrentIndex(self._last_law)
            self.edit_formula()
            return
        self._last_law = index
        self._mode_changed()

    def _sync_custom(self):
        self._saved_formula = CONFIG.get("CONTROLLER_SPEC")
        with QSignalBlocker(self.law):
            self.law.setCurrentIndex(self.law.findData("custom") if self._saved_formula else 0)
        self._last_law = self.law.currentIndex()

    def _parameter_sheet(self):
        from desktop.parameters import ParameterDialog
        from desktop.settings import save_settings
        name, spec = self.law.currentData(), self._spec()
        if not spec:
            spec = template("classic")
            for k, widget in self.gains.items():
                param = spec["parameters"]["K" + k]
                param.update(value=widget.value(), max=max(param["max"], widget.value()))
        try:
            ControllerFormula(spec)
        except (ValueError, RecursionError):
            self.edit_formula()
            return
        dialog = ParameterDialog(self, name, spec)
        if dialog.exec():
            if name == "custom":
                try:
                    save_settings({"CONTROLLER_SPEC": dialog.spec})
                except (ValueError, OSError) as exc:
                    warning(self, t("save_error"), str(exc))
            elif name == "classic" and dialog.spec == template("classic"):
                self._presets.pop(name, None)
                self._reset_gains()
            else:
                self._presets[name] = dialog.spec
            self._mode_changed()
        dialog.deleteLater()

    def edit_formula(self):
        if self.session is not None:
            return
        from desktop.formula_editor import FormulaEditor
        dialog = FormulaEditor(self)
        if dialog.exec():
            self._sync_custom()
        dialog.deleteLater()
        self._mode_changed()

    def start_session(self):
        if self.session is not None:
            return
        options = RunOptions(mode=self.mode.currentData(), strategy=self.strategy.currentData(),
                             setpoint=self.setpoint.value(), **{k: v.value() for k, v in self.gains.items()},
                             rounds=self.rounds.value(), samples=self.samples.value(),
                             speed=self.speed.currentData(), port=self.port.currentText().strip(),
                             controller_spec=self._spec(),
                             local_search=self.local_search.isChecked(),
                             robust_search=self.mode.currentData() == "python" and self.robust_search.isChecked())
        try:
            session = DesktopSession(options)
        except ValueError as exc:
            warning(self, t("check_run"), self._safe_text(exc))
            return
        self.table.clearSelection()
        self.archive.close()
        self.archive = SessionArchive()
        self.plot.clear()
        self.table.setRowCount(0)
        self.export_button.setEnabled(False)
        self.logs.clear()
        self._log_events.clear()
        self._analysis_event = {"type": "starting", "strategy": options.strategy}
        self._render_analysis()
        for metric in self.metric_cards:
            metric.value.setText("—")
        self._round = 0
        self._latest_pid = None
        self._last_sample = None
        self._metric_labels()
        self._last_phase = "connecting"
        self._elapsed_seconds = 0
        self._render_pid()
        self._render_counts()
        self._finished = False
        self._started_at = time.monotonic()
        self.session = session
        self.progress.setRange(0, options.rounds)
        self.progress.setValue(0)
        self._set_active(True)
        session.start()

    def _set_active(self, active):
        for widget in (self.mode, self.strategy, self.port, self.refresh_ports, self.probe_button, self.compare_button,
                       self.benchmark_button, self.rounds,
                       self.samples, self.speed, self.settings_button, self.law, self.edit_parameters, self.formula_button,
                       self.local_search, self.robust_search, *self.gains.values(), *self.gain_sliders.values()):
            widget.setEnabled(not active)
        self.start_button.setEnabled(not active)
        self.start_button.setVisible(not active)
        if active:
            self.gain_group.hide()
            if not self._advanced_manual:
                self.advanced_button.setChecked(False)
        self.pause_button.setEnabled(active)
        self.stop_button.setEnabled(active)
        self.pause_button.setObjectName("primary" if active else "")
        self.pause_button.style().unpolish(self.pause_button)
        self.pause_button.style().polish(self.pause_button)
        self.apply_setpoint.setEnabled(active)
        self.apply_setpoint.setVisible(active)
        self.progress.setVisible(active)
        self.reset_gains.setEnabled(not active)
        if active:
            self.control_scroll.verticalScrollBar().setValue(0)
        self._render_badge()
        if not active:
            self._mode_changed()

    def pause(self):
        if not self.session:
            return
        paused = self.session.controller.toggle_pause()
        self._render_badge()
        self._show_status("paused_hint" if paused else "resumed_hint")

    def stop(self):
        if self.session:
            self.session.controller.request_stop()
            self.stop_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.apply_setpoint.setEnabled(False)
            self._render_badge()
            self._show_status("stopping_hint")

    def _setpoint_request(self):
        if self.session:
            self.session.controller.request_setpoint(self.setpoint.value())
            self._show_status("sp_requested", value=self.setpoint.value())

    def _safe_text(self, text):
        message = str(text)
        for field in ("LLM_API_KEY", "ORCAROUTER_API_KEY"):
            key = str(CONFIG.get(field, ""))
            if key:
                message = message.replace(key, "••••")
        return message

    def _poll(self):
        if self.session is None:
            return
        changed = False
        for _ in range(1000):
            try:
                event = self.session.events.get_nowait()
            except Empty:
                break
            self._event(event)
            changed = True
        if changed:
            self.plot.update()
            self.export_button.setEnabled(self.archive.count > 0 or bool(self.archive.result))
        self._elapsed_seconds = int(time.monotonic() - self._started_at)
        self._render_counts()
        if self._finished and not self.session.running and self.session.events.empty():
            self.session = None
            self._set_active(False)
            if self._closing:
                self.close()

    def _event(self, event):
        kind = event["type"]
        if kind == "sample":
            try:
                fields = ("timestamp", "input", "setpoint", "pwm", "error", "p", "i", "d")
                if any(key in event for key in ("p2", "i2", "d2")):
                    fields += ("p2", "i2", "d2")
                values = {key: float(event[key]) for key in fields}
            except (KeyError, ValueError, TypeError, OverflowError):
                return
            if not all(math.isfinite(value) for value in values.values()):
                return
            event = {**event, **values}
            if not self.plot.add_sample({**event, "round": self.archive.round}):
                return
            self.archive.sample(event)
            self._last_sample = dict(event)
            self.metric_cards[0].value.setText(f"{event['input']:.2f}")
            self._latest_pid = {k: event[k] for k in ("p", "i", "d")}
            self._render_pid()
        elif kind == "round_metrics":
            self.archive.metrics.append(dict(event))
            self._round = event["round"]
            self.archive.round = self._round + 1
            self._set_round_metrics(event)
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [str(event["round"]), f"{event['avg_error']:.3f}", f"{event['steady_state_error']:.3f}",
                      f"{event['overshoot']:.2f}", token(event["status"]), str(event["stable_rounds"])]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, column, item)
            if self.plot.selected_round is None:
                self.table.scrollToBottom()
            self.progress.setValue(event["round"])
        elif kind == "decision":
            self._analysis_event = {**event, "analysis_summary": self._safe_text(event.get("analysis_summary", "")),
                                    "guardrail_notes": [self._safe_text(note) for note in event.get("guardrail_notes", [])]}
            self._render_analysis()
            self._append_log(self._analysis_event)
        elif kind == "rollback":
            self._analysis_event = {**event, "reason": self._safe_text(event.get("reason", ""))}
            self._render_analysis()
        elif kind == "log":
            message = self._safe_text(event.get("message", ""))
            if event.get("label") == "llm_stream":
                self._analysis_event = {"type": "stream", "message": message[-40000:]}
                self._render_analysis()
                bar = self.analysis.verticalScrollBar()
                bar.setValue(bar.maximum())
            else:
                self._append_log({**event, "message": message})
        elif kind == "lifecycle":
            phase = event.get("phase", "")
            self._last_phase = phase
            self._render_badge()
            message = self._safe_text(event.get("message", ""))
            self._append_log({**event, "message": message, "time": f"{datetime.now():%H:%M:%S}"})
            if not self.session or not (self.session.controller.is_paused or self.session.controller.should_stop):
                self._show_status("runtime", message=message)
            if phase == "error":
                self._navigate(0)
                self._analysis_event = {"type": "error", "message": message}
                self._render_analysis()
        elif kind == "session_finished":
            self.archive.result = event.get("result", {})
            reason = self.archive.result.get("completed_reason", "")
            self._finished = True
            self._last_phase = reason or "ended"
            self._render_badge()
            self._render_pid()
            if self.archive.result.get("replay"):
                self._analysis_event = {"type": "replay", "last": self._analysis_event}
                self._render_analysis()
            self._show_status("finished_hint", reason=reason or "ended")

    def export(self, kind):
        name = f"pid-session-{datetime.now():%Y%m%d-%H%M%S}.{kind}"
        path, _ = QFileDialog.getSaveFileName(self, t("export_title"), name, f"{kind.upper()} (*.{kind})", options=QFileDialog.Option.DontUseNativeDialog)
        if not path:
            return
        try:
            if kind == "csv":
                self.archive.export_csv(path)
            else:
                self.archive.export_json(path)
        except OSError as exc:
            warning(self, t("export_error"), self._safe_text(exc))
            return
        self._show_status("exported", path=path)

    def closeEvent(self, event):
        if self.session is not None:
            self._closing = True
            self.stop()
            event.ignore()
            return
        self.timer.stop()
        self.archive.close()
        event.accept()


def run_desktop(language=None) -> None:
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("LLM PID Tuner")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    window = Workbench(language=language)
    screen = app.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        window.resize(min(1440, area.width() - 50), min(940, area.height() - 70))
    window.show()
    app.exec()
