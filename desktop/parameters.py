"""Parameter worksheet for thermal controller templates and imported formulas."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QGridLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from core.controller_catalog import template
from core.controller_formula import ControllerFormula
from desktop.i18n import t, TEXT
from desktop.settings import warning
from desktop.widgets import label
from sim.formula_model import FormulaHeatingSimulator


class ParameterDialog(QDialog):
    fields = ('value', 'min', 'max', 'max_step')

    def __init__(self, parent, name, spec):
        super().__init__(parent)
        self.name, self.original = name, deepcopy(spec)
        self.setWindowTitle(t('law_selector'))
        self.resize(810, 545)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)
        layout.addWidget(label(t('law_' + name), 'section'))
        layout.addWidget(label(t('about_' + name), 'muted', True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setVerticalSpacing(12)
        grid.setAlignment(Qt.AlignTop)
        for col, field in enumerate(('key', *self.fields, 'locked')):
            grid.addWidget(label(t('law_' + field), 'subheading'), 0, col)
        self.rows = {}
        for row, key in enumerate(spec.get('parameters', {}), 1):
            caption = key
            if name != 'custom' and 'coef_' + key in TEXT:
                caption += '   ' + t('coef_' + key)
            grid.addWidget(label(caption), row, 0)
            widgets = {}
            for col, field in enumerate((*self.fields, 'locked'), 1):
                widget = QCheckBox() if field == 'locked' else QLineEdit()
                widget.setAccessibleName(key + ' ' + t('law_' + field))
                if field != 'locked':
                    widget.setMinimumWidth(75)
                grid.addWidget(widget, row, col)
                widgets[field] = widget
            self.rows[key] = widgets
        self.populate(spec)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        layout.addWidget(label(t('law_help'), 'muted', True))
        self.equations = QPlainTextEdit(spec['equations'])
        self.equations.setReadOnly(True)
        self.equations.setMaximumHeight(135)
        layout.addWidget(self.equations)
        actions = QHBoxLayout()
        if name != 'custom':
            reset = QPushButton(t('law_reset'))
            reset.clicked.connect(lambda: self.populate(template(name)))
            actions.addWidget(reset)
        copy = QPushButton(t('law_copy'))
        copy.clicked.connect(lambda: self.submit(copy_only=True))
        actions.addWidget(copy)
        actions.addStretch()
        cancel = QPushButton(t('cancel'))
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        apply = QPushButton(t('law_apply'))
        apply.setObjectName('primary')
        apply.setDefault(True)
        apply.clicked.connect(self.submit)
        actions.addWidget(apply)
        layout.addLayout(actions)

    def populate(self, spec):
        for key, row in self.rows.items():
            param = spec['parameters'][key]
            for field in self.fields:
                row[field].setText(str(param[field]))
            row['locked'].setChecked(param.get('locked', False))

    def specification(self):
        spec = deepcopy(self.original)
        for key, row in self.rows.items():
            param = spec['parameters'][key]
            param.update({field: float(row[field].text()) for field in self.fields})
            param['locked'] = row['locked'].isChecked()
        formula = ControllerFormula(spec)
        if self.name != 'custom':
            for key, item in formula.parameters.items():
                if item.minimum < 0 or (key in {'b0', 'tau', 'wc', 'ratio'} and not item.minimum):
                    raise ValueError(key)
        FormulaHeatingSimulator(formula).compute_pid()
        return spec

    def submit(self, checked=False, *, copy_only=False):
        try:
            self.spec = self.specification()
        except (ArithmeticError, ValueError) as exc:
            warning(self, t('check_run'), t('law_invalid') + '\n' + str(exc))
            return
        if copy_only:
            QApplication.clipboard().setText(json.dumps(self.spec, ensure_ascii=False, indent=2))
        else:
            self.accept()


def replay_summary(result):
    replay = result['replay']
    keys = dict(mae='lab_mae', tail='lab_tail', overshoot='lab_peak', settle='lab_settling', invalid='law_invalid_replay')
    verdict = t('law_pass' if replay['recommended'] else 'law_fail')
    lines = [t('law_verdict', status=verdict)]
    cases = replay.get('scenarios')
    if cases:
        lines.append(t('robust_summary', passed=sum(c['recommended'] for c in cases.values())))
        for name, case in cases.items():
            reason = ' · '.join(t(keys[k]) for k in case['issues']) or t('law_nochange')
            status = t('robust_pass') if case['recommended'] else t('law_recheck', issues=reason)
            lines.append(t('robust_' + name) + '    ' + status)
    if 'before' in replay:
        lines.append(t('robust_detail' if cases else 'law_detail'))
        for key in ('mae', 'tail', 'overshoot', 'settle'):
            values = [replay[side][key] for side in ('before', 'after')]
            lines.append(t(keys[key]) + '    ' + '  →  '.join('—' if v is None else f'{v:.3g}' for v in values))
    if not cases and not replay['recommended']:
        issues = ' · '.join(t(keys[k]) for k in replay['issues']) or t('law_nochange')
        lines.append(t('law_recheck', issues=issues))
    if 'harness' in result:
        report = result['harness']
        lines.append(t('law_calls', calls=report['model_calls'], runs=report['cold_rollouts']))
        if report['model_suspended']:
            lines.append(t({'budget': 'law_budget', 'observe': 'law_observe'}.get(report['stop_reason'], 'law_blocked')))
    return '\n'.join(lines)
