"""Reproducible, headless trials for the desktop thermal tuning pipeline."""
from __future__ import annotations

import csv
from contextlib import suppress
from dataclasses import asdict, dataclass
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import mean
from urllib.parse import urlsplit

from core.adapters import PythonSimEnv
from core.config import CONFIG
from core.controller_catalog import TEMPLATE_IDS, template
from core.controller_formula import ControllerFormula
from core.formula_tuning import run_formula_tuning
from core.i18n import get_language
from desktop.preview import SEEDS, verify_result
from desktop.session import _LocalizedTuner
from desktop.thermal_harness import ThermalHarness
from llm import orcarouter
from llm.client import LLMTuner
from llm.usage import usage_summary
from sim.formula_model import FormulaHeatingSimulator
from sim.runtime import SimulationController


TARGETS = (120, 200)
SAMPLES = 100
CONVERGENCE = dict(GOOD_ENOUGH_AVG_ERROR=.5, GOOD_ENOUGH_STEADY_STATE_ERROR=.5,
                   GOOD_ENOUGH_OVERSHOOT=1., REQUIRED_STABLE_ROUNDS=3)
COOLING_STEP = dict(time_s=30, factor=1.3)


@dataclass(frozen=True)
class Model:
    name: str
    input_per_million: float | None = None
    output_per_million: float | None = None

    def __post_init__(self):
        if (not self.name or len(self.name) > 150 or self.name.startswith(('=', '+', '-', '@'))
                or '://' in self.name or self.name.startswith('sk-') or not self.name.isprintable() or self.name != self.name.strip()):
            raise ValueError('invalid model ID')
        rates = self.input_per_million, self.output_per_million
        if rates != (None, None) and not all(r is not None and isfinite(r) and 0 <= r <= 1e9 for r in rates):
            raise ValueError('supply both rates or neither')


@dataclass(frozen=True)
class Plan:
    laws: tuple[str, ...] = ('classic',)
    rounds: int = 12
    repeats: int = 1
    attempt_limit: int = 4
    models: tuple[Model, ...] = ()  # Empty by default: no client, account or internet required.

    def __post_init__(self):
        if not self.laws or len(set(self.laws)) != len(self.laws) or not set(self.laws) <= set(TEMPLATE_IDS):
            raise ValueError('invalid controller selection')
        if len(self.models) > 5 or len({m.name for m in self.models}) != len(self.models):
            raise ValueError('select at most five distinct models')
        if not (2 <= self.rounds <= 30 and 1 <= self.repeats <= 5 and 1 <= self.attempt_limit <= 6):
            raise ValueError('invalid budget')

    @property
    def cases(self):
        return [dict(law=law, target=target, seed=101+i) for i in range(self.repeats)
                for law in self.laws for target in TARGETS]

    @property
    def max_attempts(self):
        return len(self.cases) * len(self.models) * self.attempt_limit


def check_connection(plan):
    """Local preflight only. In particular, do not probe or switch providers."""
    if not plan.models:
        return
    secrets = [str(CONFIG.get(k) or '').strip() for k in ('LLM_API_KEY', 'ORCAROUTER_API_KEY')]
    if any(key and (key == model.name or len(key) >= 8 and key in model.name)
           for key in secrets for model in plan.models):
        raise ValueError('invalid model ID')
    if orcarouter.is_orcarouter_provider(CONFIG['LLM_PROVIDER']):
        credential = orcarouter.resolve_credential(CONFIG)
        if not credential.is_set or credential.state == orcarouter.REAUTH_NEEDED:
            raise ConnectionError
        url = orcarouter.resolve_origins(CONFIG).api_base
    else:
        url = str(CONFIG['LLM_API_BASE_URL'])
    try:
        address = urlsplit(url)
        host = address.hostname
    except ValueError:
        raise ConnectionError from None
    if address.scheme not in ('http', 'https') or not host:
        raise ConnectionError
    # Local compatible servers may intentionally run without a key.
    if host in ('api.openai.com', 'api.anthropic.com') and secrets[0] in ('', 'your-api-key-here'):
        raise ConnectionError
    return host


class _TrialTuner(_LocalizedTuner):
    """The shared client's abort hook also gates negotiation, retries and HTTP fallback."""
    def __init__(self, model, limit, controller):
        self.limit = limit
        provider = CONFIG['LLM_PROVIDER']
        key = '' if orcarouter.is_orcarouter_provider(provider) else CONFIG['LLM_API_KEY']
        super().__init__(LLMTuner(key, CONFIG['LLM_API_BASE_URL'], model.name, provider,
                                  emit_console=False, timeout=CONFIG.get('LLM_REQUEST_TIMEOUT', 60),
                                  abort_check=lambda: controller.should_stop or self.budget_exhausted))

    def close(self):
        self.tuner.abort_check = None
        for client in (self.tuner.client, getattr(self.tuner.llm_client, 'session', None)):
            if client is not None:
                with suppress(Exception):
                    client.close()

    @property
    def budget_exhausted(self):
        return len(self.tuner.usage_attempts) >= self.limit


class _PrivateEvents:
    # Do not append experiments to the user's live session CSV or UI history.
    export_csv = False

    def publish(self, event_type, **payload):
        pass


def _changes(history):
    """Count only changes confirmed by a subsequent measurement, ignoring holds."""
    direction, seen = {}, set()
    reversals = revisits = model_updates = local_updates = 0
    for previous, current in zip(history, history[1:]):
        a, b = previous['parameters'], current['parameters']
        moved = [k for k in a if not isclose(a[k], b[k], abs_tol=1e-10)]
        if not moved:
            continue
        seen.add(tuple(sorted(a.items())))
        revisits += tuple(sorted(b.items())) in seen
        model_updates += previous.get('source') == 'model'
        local_updates += previous.get('source') == 'local'
        for k in moved:
            up = b[k] > a[k]
            reversals += k in direction and up != direction[k]
            direction[k] = up
    return dict(reversals=reversals, revisits=revisits, model_updates=model_updates, local_updates=local_updates)


def _account(model, usage):
    tokens = usage['reported_tokens']
    complete = usage['usage_complete']
    cost = 0. if not usage['transport_attempts'] else None
    if model and complete and model.input_per_million is not None:
        cost = (tokens['input_tokens'] * model.input_per_million +
                tokens['output_tokens'] * model.output_per_million) / 1e6
    return dict(requests=usage['logical_requests'], attempts=usage['transport_attempts'],
                usage_complete=complete, reported_tokens=tokens, estimated_cost=cost,
                tokens=tokens['input_tokens'] + tokens['output_tokens'] if complete else None,
                api_seconds=sum(a['elapsed_sec'] for a in usage['attempts']))


def _trial(plan, model, case, controller):
    row = dict(**case, model=model.name if model else None, status='error', success=False)
    tuner = None
    try:
        formula = ControllerFormula(template(case['law']))
        sim = FormulaHeatingSimulator(formula, random_seed=case['seed'])
        sim.set_setpoint(case['target'])
        sim.target_steps = SAMPLES
        env = PythonSimEnv(sim, case['target'], controller)
        env.controller_formula = formula
        env.formula_offline = model is None
        env.sample_callback = lambda _: None
        harness = env.thermal_harness = ThermalHarness(formula, controller, offline=model is None)
        harness.limit = CONVERGENCE['GOOD_ENOUGH_OVERSHOOT']
        if model:
            tuner = _TrialTuner(model, plan.attempt_limit, controller)
        result = run_formula_tuning(env, tuner, 'python_sim', _PrivateEvents(), controller,
                                    max_rounds=plan.rounds, convergence=CONVERGENCE)
        history = result['experiments']
        row.update(rounds=result['rounds_completed'], converged=result['converged'],
                   verified=result['final_parameters_verified'], final=result['final_parameters'],
                   final_metrics=result['final_metrics'], history=history, harness=harness.report(),
                   rollbacks=result['rollback_count'], **_changes(history))
        if result['stopped'] or controller.should_stop:
            raise InterruptedError
        if result['error'] or not row['verified']:
            return row
        args = (case['target'], formula.initial_parameters, row['final'], formula, harness.limit, controller)
        replay = verify_result(*args)
        stress = verify_result(*args, cooling_step=COOLING_STEP)
        status = 'complete'
        if model and (tuner.permanent_failure or not any(a['completed'] for a in result['llm_usage']['attempts'])):
            status = 'rejected'
        elif model and not row['model_updates']:
            status = 'local_only'
        row.update(status=status, replay=replay, stress=stress,
                   success=status == 'complete' and row['converged'] and replay['recommended'])
    except InterruptedError:
        row['status'] = 'cancelled'
    except Exception:
        # Provider errors can contain credentials, URLs and response bodies. Never export them.
        row['status'] = 'cancelled' if controller.should_stop else 'error'
    finally:
        row.update(_account(model, tuner.get_usage_summary() if tuner else usage_summary([])))
        if tuner:
            tuner.close()
    return row


def summarize(rows, planned):
    finished = [r for r in rows if 'replay' in r]
    converged = [r['rounds'] for r in finished if r['converged']]
    complete = len(rows) == planned and not any(r['status'] == 'cancelled' for r in rows)

    def total(key):
        return sum(r[key] for r in rows) if all(r[key] is not None for r in rows) else None

    def rate(passed):
        return sum(passed) / planned if complete else None

    return dict(model=rows[0]['model'], planned=planned, measured=len(finished), complete=complete,
                success_rate=rate(r['success'] for r in rows),
                convergence_rate=rate(r['converged'] for r in finished),
                convergence_rounds=mean(converged) if converged else None,
                replay_rate=rate(r['replay']['recommended'] for r in finished),
                stress_rate=rate(r['stress']['recommended'] for r in finished),
                local_only=sum(r['status'] == 'local_only' for r in rows),
                failures=sum(r['status'] in ('error', 'rejected', 'skipped') for r in rows),
                mae=mean(r['replay']['after']['mae'] for r in finished) if finished else None,
                **{k: total(k) for k in ('requests', 'attempts', 'tokens', 'estimated_cost', 'api_seconds')},
                **{k: sum(r[k] for r in finished) for k in ('model_updates', 'local_updates', 'reversals', 'revisits', 'rollbacks')})


def run_benchmark(plan, controller=None, *, on_start=None, on_result=None):
    check_connection(plan)
    controller = controller or SimulationController()
    cases = plan.cases
    rows, blocked = [], set()
    for case in cases:
        for model in (None, *plan.models):
            if controller.should_stop:
                break
            if on_start:
                on_start(model.name if model else None, case)
            if model in blocked:
                row = dict(**case, model=model.name, status='skipped', success=False,
                           **_account(model, usage_summary([])))
            else:
                row = _trial(plan, model, case, controller)
                if model and row['status'] in ('rejected', 'error'):
                    blocked.add(model)
            rows.append(row)
            if on_result:
                on_result(row)
        if controller.should_stop:
            break
    summary = [summarize([row for row in rows if row['model'] == name], len(cases))
               for name in dict.fromkeys(row['model'] for row in rows)]
    for entry in summary:
        # Same cases and weights only. A missing or incomplete pair is not a win.
        baseline = summary[0]
        comparable = all(s['measured'] == len(cases) and not s['failures'] for s in (baseline, entry))
        entry['mae_delta'] = entry['mae'] - baseline['mae'] if entry['model'] and comparable else None
    provider = str(CONFIG['LLM_PROVIDER'])
    if not provider.replace('_', '').replace('-', '').isalnum():
        provider = 'custom'
    return dict(suite='thermal-v1', plan=asdict(plan), cases=cases, samples=SAMPLES,
                convergence=CONVERGENCE.copy(), holdout_seeds=SEEDS, cooling_step=COOLING_STEP.copy(),
                templates={name: template(name) for name in plan.laws}, language=get_language(),
                provider=provider if plan.models else None, max_attempts=plan.max_attempts,
                cancelled=controller.should_stop, summary=summary, trials=rows)


def export_report(report, path):
    path = Path(path)
    if path.suffix.lower() == '.json':
        path.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf8')
        return
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        fields = ('strategy', 'model', 'law', 'target', 'seed', 'status', 'success', 'rounds', 'converged', 'verified',
                  'requests', 'attempts', 'tokens', 'input_tokens', 'output_tokens', 'usage_complete',
                  'estimated_cost', 'api_seconds',
                  'model_updates', 'local_updates', 'reversals', 'revisits', 'rollbacks', 'replay_pass',
                  'stress_pass', 'mae', 'tail', 'overshoot', 'settle', 'final')
        writer = csv.DictWriter(stream, fields, extrasaction='ignore')
        writer.writeheader()
        for row in report['trials']:
            replay = row.get('replay', {})
            writer.writerow({**row, **replay.get('after', {}), **row['reported_tokens'],
                             'strategy': 'model' if row['model'] else 'baseline',
                             'replay_pass': replay.get('recommended'),
                             'stress_pass': row.get('stress', {}).get('recommended'),
                             'final': json.dumps(row['final']) if row.get('final') else ''})
