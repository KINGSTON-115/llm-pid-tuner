"""Opt-in model comparison. Only the worker touches the simulation or client."""
from __future__ import annotations

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView,
    QLineEdit, QMessageBox, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout,
)

from core.config import CONFIG
from core.controller_catalog import TEMPLATE_IDS
from desktop.benchmark import Model, Plan, check_connection, export_report, run_benchmark
from desktop.controls import QComboBox, QSpinBox
from desktop.i18n import t
from desktop.settings import warning
from desktop.theme import PALETTES
from desktop.widgets import card, label
from sim.runtime import SimulationController


def _number(value):
    return '—' if value is None else f'{value:.4g}'


def _percent(value):
    return '—' if value is None else f'{value:.0%}'


def _pass(value):
    return '—' if value is None else t('bench_ok' if value else 'bench_miss')


def _name(model):
    return model or t('bench_baseline')


class ModelDialog(QDialog):
    def __init__(self, parent, models):
        super().__init__(parent)
        self.setWindowTitle(t('bench_models'))
        self.resize(610, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        layout.addWidget(label(t('bench_prices', provider=CONFIG['LLM_PROVIDER']), 'muted', True))
        grid = QGridLayout()
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        keys = ('model', 'bench_input', 'bench_output')
        for col, key in enumerate(keys):
            grid.addWidget(label(t(key)), 0, col)
        self.fields = []
        for i in range(5):
            fields = [QLineEdit() for _ in keys]
            for j, field in enumerate(fields):
                field.setAccessibleName(f'{t(keys[j])} {i+1}')
                grid.addWidget(field, i+1, j)
            if i < len(models):
                model = models[i]
                fields[0].setText(model.name)
                if model.input_per_million is not None:
                    fields[1].setText(str(model.input_per_million))
                    fields[2].setText(str(model.output_per_million))
            elif not i:
                fields[0].setText(str(CONFIG['LLM_MODEL_NAME']))
            self.fields.append(fields)
        layout.addLayout(grid)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for key, action in (('cancel', self.reject), ('ok', self.accept)):
            button = QPushButton(t(key))
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def accept(self):
        try:
            models = []
            for fields in self.fields:
                name, a, b = [f.text().strip() for f in fields]
                if name or a or b:
                    models.append(Model(name, float(a) if a else None, float(b) if b else None))
            self.models = tuple(models)
            check_connection(Plan(models=self.models))
        except ValueError:
            warning(self, t('check_run'), t('bench_invalid'))
            return
        except ConnectionError:
            warning(self, t('check_run'), t('bench_connection'))
            return
        super().accept()


class BenchmarkWorker(QThread):
    starting = Signal(object, object)
    measured = Signal(object)

    def __init__(self, parent, plan):
        super().__init__(parent)
        self.plan = plan
        self.controller = SimulationController()
        self.report = None

    def run(self):
        try:
            self.report = run_benchmark(self.plan, self.controller, on_start=self.starting.emit,
                                        on_result=self.measured.emit)
        except Exception:
            # Do not surface raw SDK errors in a dialog or file.
            self.report = None


def _table(colors, *columns):
    table = QTableWidget(0, len(columns))
    table.colors = colors
    table.setHorizontalHeaderLabels([t(key) if key != 'Tokens' else key for key in columns])
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(37)
    header = table.horizontalHeader()
    header.setMinimumSectionSize(72)
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    return table


def _append(table, *values):
    row = table.rowCount()
    table.insertRow(row)
    for col, value in enumerate(values):
        text = str(value) if value is not None else '—'
        item = QTableWidgetItem(text)
        item.setToolTip(text)
        if col:
            item.setTextAlignment(Qt.AlignCenter)
        if col and text in (t('bench_ok'), t('bench_miss'), t('bench_unstable'), t('bench_rejected'), t('bench_error')):
            item.setForeground(QColor(table.colors.accent if text == t('bench_ok') else table.colors.danger))
        table.setItem(row, col, item)


class BenchmarkDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(t('benchmark'))
        self.resize(1020, 650)
        self.worker = None
        self.closing = False
        self.models = ()
        self.report = parent.benchmark_report
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(12)
        title = QHBoxLayout()
        title.addWidget(label(t('benchmark'), 'section'))
        title.addSpacing(10)
        title.addWidget(label(t('bench_plant'), 'muted'))
        title.addStretch()
        self.exports = []
        for kind in ('CSV', 'JSON'):
            button = QPushButton(f"{t('export')} · {kind}")
            button.clicked.connect(lambda checked=False, kind=kind: self.export(kind))
            title.addWidget(button)
            self.exports.append(button)
        layout.addLayout(title)
        controls, form = card()
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        self.law = QComboBox()
        for law in TEMPLATE_IDS:
            self.law.addItem(t('law_' + law), (law,))
        self.law.addItem(t('bench_all'), TEMPLATE_IDS)
        selected = parent.law.currentData()
        if selected in TEMPLATE_IDS:
            self.law.setCurrentIndex(TEMPLATE_IDS.index(selected))
        self.rounds, self.repeats, self.cap = QSpinBox(), QSpinBox(), QSpinBox()
        self.rounds.setRange(2, 30)
        self.rounds.setValue(12)
        self.repeats.setRange(1, 5)
        self.cap.setRange(1, 6)
        self.cap.setValue(4)
        if self.report:
            previous = self.report['plan']
            laws = previous['laws']
            self.law.setCurrentIndex(TEMPLATE_IDS.index(laws[0]) if len(laws) == 1 else len(TEMPLATE_IDS))
            self.rounds.setValue(previous['rounds'])
            self.repeats.setValue(previous['repeats'])
            self.cap.setValue(previous['attempt_limit'])
        self.inputs = (self.law, self.rounds, self.repeats, self.cap)
        for i, (widget, key) in enumerate(zip(self.inputs, ('law_selector', 'rounds', 'bench_repeats', 'bench_cap'))):
            grid.addWidget(label(t(key), 'muted'), 0, i)
            grid.addWidget(widget, 1, i)
            widget.setAccessibleName(t(key))
            grid.setColumnStretch(i, 2 if i == 0 else 1)
        self.edit = QPushButton()
        self.edit.clicked.connect(self.edit_models)
        grid.addWidget(self.edit, 1, 4)
        self.start = QPushButton(t('bench_start'))
        self.start.setObjectName('primary')
        self.start.clicked.connect(self.run)
        grid.addWidget(self.start, 1, 5)
        form.addLayout(grid)
        self.budget = label('', 'muted', True)
        form.addWidget(self.budget)
        layout.addWidget(controls)
        self.law.currentIndexChanged.connect(self.update_budget)
        for widget in self.inputs[1:]:
            widget.valueChanged.connect(self.update_budget)
        self.update_budget()

        self.intro, intro = card()
        intro.addStretch()
        intro.addWidget(label('THERMAL  /  V1', 'eyebrow'))
        intro.addWidget(label(t('bench_intro'), 'section'))
        intro.addWidget(label(t('bench_guide'), '', True))
        intro.addWidget(label(t('bench_protocol'), 'muted', True))
        intro.addStretch()
        layout.addWidget(self.intro, 1)
        colors = PALETTES[parent.preferences.resolved_theme]
        self.tabs = QTabWidget()
        self.scores = _table(colors, 'model', 'bench_success', 'bench_converged', 'bench_mean', 'bench_replay', 'bench_stress',
                             'lab_mae', 'bench_delta', 'bench_fallback', 'bench_failures')
        self.costs = _table(colors, 'model', 'bench_requests', 'bench_attempts', 'Tokens', 'bench_cost', 'bench_seconds',
                            'bench_updates', 'bench_local', 'bench_flips', 'bench_revisits', 'bench_rollbacks')
        self.trials = _table(colors, 'model', 'law_selector', 'target', 'bench_seed', 'bench_outcome', 'bench_rounds',
                             'bench_replay', 'bench_stress', 'lab_mae', 'bench_gain', 'lab_peak')
        for table, key in ((self.scores, 'bench_scores'), (self.costs, 'bench_costs'), (self.trials, 'bench_trials')):
            self.tabs.addTab(table, t(key))
        layout.addWidget(self.tabs, 1)
        self.note = label('', 'muted', True)
        self.note.setToolTip(t('bench_protocol'))
        self.tabs.currentChanged.connect(self.update_note)
        self.trials.itemSelectionChanged.connect(self.update_note)
        layout.addWidget(self.note)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        bottom = QHBoxLayout()
        self.status = label(t('ready'), 'muted', True)
        bottom.addWidget(self.status, 1)
        self.stop = QPushButton(t('stop'))
        self.stop.setObjectName('danger')
        self.stop.clicked.connect(self.cancel)
        bottom.addWidget(self.stop)
        self.close_button = QPushButton(t('lab_close'))
        self.close_button.clicked.connect(self.reject)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        if self.report:
            for row in self.report['trials']:
                self.add_trial(row)
            self.show_report()
        self.busy(False)

    def plan(self):
        return Plan(tuple(self.law.currentData()), self.rounds.value(), self.repeats.value(), self.cap.value(), self.models)

    def update_budget(self):
        plan = self.plan()
        self.edit.setText(t('bench_edit', n=len(self.models)) if self.models else t('bench_add'))
        self.edit.setToolTip('\n'.join(m.name for m in self.models))
        self.cap.setEnabled(bool(self.models))
        n = len(plan.cases) * (1 + len(self.models))
        self.budget.setText(t('bench_budget', provider=CONFIG['LLM_PROVIDER'], n=n, limit=plan.max_attempts)
                            if self.models else t('bench_offline', n=n))

    def edit_models(self):
        dialog = ModelDialog(self, self.models)
        if dialog.exec():
            self.models = dialog.models
            self.update_budget()
        dialog.deleteLater()

    def confirm(self, plan):
        try:
            host = check_connection(plan)
        except (ValueError, ConnectionError):
            warning(self, t('check_run'), t('bench_connection'))
            return False
        message = t('bench_confirm', provider=f"{CONFIG['LLM_PROVIDER']} · {host}", limit=plan.max_attempts,
                    models='\n'.join(m.name for m in plan.models))
        box = QMessageBox(QMessageBox.Question, t('benchmark'), message, parent=self)
        box.setTextFormat(Qt.PlainText)
        ok = box.addButton(t('bench_live'), QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton(t('cancel'), QMessageBox.RejectRole))
        box.exec()
        approved = box.clickedButton() == ok
        box.deleteLater()
        return approved

    def busy(self, active):
        for widget in (*self.inputs, self.edit, self.start):
            widget.setEnabled(not active)
        self.cap.setEnabled(not active and bool(self.models))
        for button in self.exports:
            button.setEnabled(not active and bool(self.report and self.report['trials']))
        self.stop.setVisible(active)
        self.stop.setEnabled(active)
        self.progress.setVisible(active)
        self.close_button.setVisible(not active)
        self.intro.setVisible(not active and not self.report)
        self.tabs.setVisible(active or bool(self.report))
        self.note.setVisible(bool(self.report))

    def run(self):
        if self.worker:
            return
        plan = self.plan()
        if plan.models and not self.confirm(plan):
            return
        self.report = None
        for table in (self.scores, self.trials, self.costs):
            table.setRowCount(0)
        self.tabs.setCurrentWidget(self.trials)
        self.progress.setRange(0, len(plan.cases) * (len(plan.models)+1))
        self.progress.setValue(0)
        self.busy(True)
        self.worker = BenchmarkWorker(self, plan)
        self.worker.starting.connect(self.show_case)
        self.worker.measured.connect(self.add_trial)
        self.worker.finished.connect(self.finished_run)
        self.worker.start()

    def show_case(self, model, case):
        if self.worker and not self.worker.controller.should_stop:
            self.status.setText(t('bench_progress', i=self.trials.rowCount()+1, n=self.progress.maximum(),
                                  model=_name(model), law=t('law_' + case['law']), target=case['target']))

    def add_trial(self, row):
        replay = row.get('replay', {})
        metrics = replay.get('after', {})
        before = replay.get('before', {}).get('mae')
        gain = 1 - metrics['mae'] / before if before else None
        outcome = row['status']
        if outcome == 'complete':
            outcome = 'ok' if row['success'] else 'miss' if row['converged'] else 'unstable'
        _append(self.trials, _name(row['model']), t('law_' + row['law']), row['target'], row['seed'],
                t('bench_' + outcome), row.get('rounds'), _pass(replay.get('recommended')),
                _pass(row.get('stress', {}).get('recommended')), _number(metrics.get('mae')),
                _percent(gain), _number(metrics.get('overshoot')))
        self.progress.setValue(self.trials.rowCount())
        self.trials.scrollToBottom()

    def show_report(self):
        for s in self.report['summary']:
            _append(self.scores, _name(s['model']), _percent(s['success_rate']), _percent(s['convergence_rate']),
                    _number(s['convergence_rounds']), _percent(s['replay_rate']), _percent(s['stress_rate']),
                    _number(s['mae']), _number(s['mae_delta']), s['local_only'], s['failures'])
            _append(self.costs, _name(s['model']), s['requests'], s['attempts'], s['tokens'], _number(s['estimated_cost']),
                    _number(s['api_seconds']), s['model_updates'], s['local_updates'], s['reversals'], s['revisits'], s['rollbacks'])
        self.tabs.setCurrentWidget(self.scores if self.report['plan']['models'] else self.trials)
        self.trials.selectRow(0)
        self.update_note()
        status = 'bench_cancelled' if self.report['cancelled'] else 'ended'
        self.status.setText(t('bench_done', status=t(status), n=self.trials.rowCount(),
                              calls=sum(s['attempts'] for s in self.report['summary'])))

    def update_note(self):
        if self.tabs.currentWidget() == self.costs:
            text = t('bench_cost_note')
        elif self.tabs.currentWidget() == self.trials and self.report and self.trials.currentRow() >= 0:
            row = self.report['trials'][self.trials.currentRow()]
            metrics = row.get('replay', {}).get('after', {})
            params = '   '.join(f'{k}={v:.4g}' for k, v in (row.get('final') or {}).items())
            text = t('bench_detail', params=params or '—', tail=_number(metrics.get('tail')),
                     settle=_number(metrics.get('settle')), calls=row['attempts'])
            if row['status'] in ('rejected', 'error', 'skipped'):
                text = t('bench_trouble') + '  ' + text
            elif 'replay' in row and not row['replay']['recommended']:
                keys = {'overshoot': 'lab_peak', 'mae': 'lab_mae', 'tail': 'lab_tail', 'settle': 'lab_settling'}
                issues = ', '.join(t(keys[k]) for k in row['replay']['issues'])
                text += '\n' + t('bench_reason', issues=issues or t('bench_unchanged'))
        else:
            text = t('bench_results_note')
        self.note.setText(text)

    def cancel(self):
        if self.worker:
            self.worker.controller.request_stop()
            self.stop.setEnabled(False)
            self.status.setText(t('stopping'))

    def finished_run(self):
        self.report = self.worker.report
        self.worker.deleteLater()
        self.worker = None
        if self.report:
            self.parent().benchmark_report = self.report
            self.show_report()
        else:
            self.status.setText(t('bench_error'))
        self.busy(False)
        if self.closing:
            self.reject()

    def reject(self):
        if self.worker:
            self.closing = True
            self.cancel()
            return
        super().reject()

    def export(self, kind):
        ext = kind.lower()
        path, _ = QFileDialog.getSaveFileName(self, t('export_title'), f'thermal-v1.{ext}', f'{kind} (*.{ext})')
        if path:
            try:
                export_report(self.report, path if path.lower().endswith('.'+ext) else path+'.'+ext)
            except (OSError, ValueError):
                warning(self, t('export_error'), t('bench_export_fail'))
