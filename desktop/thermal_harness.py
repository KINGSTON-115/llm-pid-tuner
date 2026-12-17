"""One bounded model turn, then deterministic screening on the known thermal plant.

Nothing here is used to predict external equipment. The live tuning engines retain
ownership of measurement, rollback, stopping, and writes.
"""
import json
from math import isfinite

from core.config import CONFIG
from core.controller_formula import finite
from core.env import controller_requests_abort
from core.local_search import candidate_grid, parameter_signature
from desktop.preview import screen_candidates
from pid_safety import apply_pid_guardrails, get_pid_limits
from sim.model import CONTROL_INTERVAL, INITIAL_TEMP


def _compact(item):
    if isinstance(item, dict):
        return {k: _compact(v) for k, v in item.items()}
    if isinstance(item, list):
        return [_compact(v) for v in item]
    return float(f'{item:.6g}') if isinstance(item, float) else item


def _score(m):
    return (m['mae'] + 1.2 * m['tail'] + .6 * (m['overshoot'] or 0.)
            + .06 * (m['settle'] if m['settle'] is not None else 65.) + .002 * m['variation'])


def _proposals(reply, choices, current):
    """No code, expressions, or tool instructions from a model. Only numeric patches."""
    if not isinstance(reply, dict):
        return []
    if str(reply.get('tuning_action', '')).upper() not in ('', 'ADJUST_PID', 'ADJUST_PARAMETERS'):
        return []
    if 'pick' in reply:
        index = reply['pick']
        return [choices[index-1]['changes']] if type(index) is int and 1 <= index <= len(choices) else []
    if 'candidates' in reply:
        patches = reply['candidates']
    elif 'parameters' in reply:
        patches = [reply['parameters']]
    elif set(current) == set('pid'):
        patches = [{k: reply[k] for k in 'pid' if k in reply}]
    else:
        return []
    if not isinstance(patches, list):
        return []
    result = []
    for patch in patches[:3]:
        if not isinstance(patch, dict) or not patch or not patch.keys() <= current.keys():
            continue
        try:
            result.append({k: finite(float(v) if isinstance(v, str) else v) for k, v in patch.items()})
        except (TypeError, ValueError, OverflowError):
            continue
    return result


class ThermalHarness:
    def __init__(self, formula, controller, *, offline=False, prescreen=True):
        self.formula, self.controller = formula, controller
        self.offline, self.prescreen = offline, prescreen
        self.history, self.cache, self.tried = [], {}, set()
        self.target_start = self.target_calls = self.holds = 0
        self.stop_reason = None
        self.target = None
        self.calls = self.misses = self.next_call = self.rollouts = 0
        self.blocked = False
        self.limit = CONFIG['GOOD_ENOUGH_OVERSHOOT']
        self.pid_limits = get_pid_limits('python_sim')

    def _forecasts(self, candidates):
        # Filter duplicates and cache hits before running the native batch. Keep
        # projection order for score ties, regardless of worker completion order.
        keys = [parameter_signature(p) for p in candidates]
        missing = {k: p for k, p in zip(keys, candidates) if k not in self.cache}
        if missing:
            scores = screen_candidates(self.target, list(missing.values()), self.formula, self.controller)
            self.rollouts += len(missing)
            for key, score in zip(missing, scores):
                self.cache[key] = score if score and isfinite(_score(score)) else None
        return [self.cache[k] for k in keys]

    def _project(self, current, patch):
        if self.formula:
            return self.formula.project(current, patch)
        return apply_pid_guardrails(current, patch, self.pid_limits)

    def _bounds(self, current):
        if self.formula:
            return {k: dict(min=p.minimum, max=p.maximum, max_step=p.max_step, locked=p.locked)
                    for k, p in self.formula.parameters.items()}
        upper, _ = self._project(current, {k: p['max'] for k, p in self.pid_limits.items()})
        return {k: dict(min=p['min'], max=upper[k], max_step=max(current[k] - p['min'], upper[k] - current[k]))
                for k, p in self.pid_limits.items()}

    def _ask(self, tuner, current, bounds, samples, metrics, baseline, choices, rejected):
        spec = self.formula
        structure = spec.specification['equations'] if spec else 'acc=clip(delay(acc)+dt*error,-500,500);u=p*error+i*acc+d*(error-delay(error))/dt'
        limits = spec.output_limits if spec else [0, 255]
        packet = dict(target=self.target, dt=CONTROL_INTERVAL, output_limits=limits,
                      equation=structure, output=spec.output if spec else 'u', current=current,
                      bounds={k: [p['min'], p['max'], p['max_step']] for k, p in bounds.items() if not p.get('locked')},
                      locked=[k for k, p in bounds.items() if p.get('locked')],
                      live=dict(status=metrics['status'], mae=metrics['avg_error'], tail=metrics['steady_state_error'],
                                overshoot=metrics['overshoot'],
                                input_pwm=[[s['input'], s['pwm']] for s in (samples[0], samples[len(samples)//2], samples[-1])]),
                      cold_start=INITIAL_TEMP, forecast=baseline, choices=choices, overshoot_limit=self.limit,
                      avoid=[dict(row) for row in sorted(rejected)[:3]],
                      recent=[{k: row[k] for k in ('measured', 'mae', 'source', 'accepted')}
                              for row in self.history[max(self.target_start, len(self.history)-3):]])
        self.calls += 1
        self.target_calls += 1
        return tuner.analyze(json.dumps(_compact(packet), separators=(',', ':'), allow_nan=False), '',
                             tuning_mode='python_sim', prompt_context={'thermal_contract': True})

    def decide(self, current, samples, metrics, index, tuner, on_request, rejected):
        try:
            return self._decide(current, samples, metrics, index, tuner, on_request, rejected)
        except InterruptedError:
            return dict(tuning_action='OBSERVE', source='hold')

    def _decide(self, current, samples, metrics, index, tuner, on_request, rejected):
        target = metrics['setpoint']
        if self.target != target:
            self.target = target
            self.tried.clear()
            self.cache.clear()
            self.target_start = len(self.history)
            self.next_call = self.holds = self.target_calls = 0
            if self.stop_reason in ('budget', 'observe'):
                self.stop_reason = None
                self.blocked = False
        if any(p['setpoint'] != target for p in samples):
            return dict(tuning_action='OBSERVE', source='hold', analysis_summary='Target changed; collect a full window.')
        self.tried.add(parameter_signature(current))
        bounds = self._bounds(current)
        base, = self._forecasts([current])
        eligible = {}

        def consider(patches, source):
            if base is None:
                return
            pending = []
            for patch in patches:
                params, notes = self._project(current, patch)
                key = parameter_signature(params)
                if key not in self.tried and key not in rejected:
                    pending.append((key, params, notes))
            scores = self._forecasts([params for _, params, _ in pending])
            for (key, params, notes), m in zip(pending, scores):
                if not m or m['overshoot'] is None or m['overshoot'] > .8 * self.limit:
                    continue
                if m['tail'] > base['tail'] * 1.1 + .2 or _score(m) >= _score(base) - max(.02, .005 * _score(base)):
                    continue
                changes = {k: v for k, v in params.items() if v != current[k]}
                eligible[key] = dict(changes=changes, forecast=m, source=source, notes=notes)

        def local():
            # Avoid a large configured PID range making the first search jump to the ceiling.
            grid = bounds if self.formula else {
                k: {**p, 'max_step': max(abs(current[k]) * .75, .01)} for k, p in bounds.items()}
            patches = candidate_grid(current, grid, max_candidates=17, coordinate_offset=(index-1)*4)[1:]
            # P and I often need to move together; independent steps can both regress.
            p, i = ('Kp', 'Ki') if self.formula else ('p', 'i')
            if p in current and i in current and not bounds[p].get('locked') and not bounds[i].get('locked'):
                for dp, di in ((.5, .5), (.5, .8), (.2, .3), (.1, .15), (0., .05), (-.2, -.2)):
                    patches.append({p: current[p] * (1+dp), i: current[i] * (1+di)})
            consider(patches, 'local')

        def ranked():
            return sorted(eligible.values(), key=lambda row: _score(row['forecast']))

        ask = not self.offline and not self.blocked and index >= self.next_call
        if self.stop_reason == 'observe':
            return dict(tuning_action='OBSERVE', source='hold', analysis_summary='No validated improvement; holding parameters.')
        if self.prescreen or not ask:
            local()
        reply, hold, model_valid = None, False, False
        if ask and not controller_requests_abort(self.controller):
            choices = [dict(pick=i, changes=row['changes'], forecast=row['forecast'])
                       for i, row in enumerate(ranked()[:3], 1)]
            on_request()
            reply = self._ask(tuner, current, bounds, samples, metrics, base, choices, rejected)
            if controller_requests_abort(self.controller):
                raise InterruptedError
            hold = isinstance(reply, dict) and str(reply.get('tuning_action')).upper() == 'OBSERVE'
            proposals = _proposals(reply, choices, current)
            consider(proposals, 'model')
            model_valid = hold or any(row['source'] == 'model' for row in eligible.values())
            self.misses = 0 if model_valid else self.misses + 1
            # Don't repeatedly pay for invalid JSON, no-ops or rejected reversals.
            self.holds = self.holds + 1 if hold else 0
            if getattr(tuner, 'permanent_failure', False) is True:
                self.stop_reason = 'transport'
            elif self.misses >= 2:
                self.stop_reason = 'ineffective'
            elif self.holds >= 2:
                self.stop_reason = 'observe'
            elif self.target_calls >= 6 or getattr(tuner, 'budget_exhausted', False) is True:
                self.stop_reason = 'budget'
            self.blocked = self.stop_reason is not None
            self.next_call = index + (2 if model_valid else 3)
            if not hold and not self.prescreen and not eligible:
                local()
        chosen = ranked()[0] if eligible and not hold else None
        source = chosen['source'] if chosen else ('model' if hold else 'hold')
        params = {**current, **chosen['changes']} if chosen else current
        if chosen:
            self.tried.add(parameter_signature(params))
        summary = 'Local replay improved; verify in the next window.' if chosen else 'No validated improvement; holding parameters.'
        if source == 'model':
            model_text = reply.get('analysis_summary')
            if model_text and model_text != 'No analysis summary provided.':
                summary = str(model_text)[:300]
        elif ask:
            summary = 'Model proposal not selected. ' + summary
        self.history.append(dict(round=index, target=target, measured=current, mae=metrics['avg_error'], source=source,
                                 requested=ask, accepted=params, forecast=chosen['forecast'] if chosen else base))
        return dict(tuning_action=('ADJUST_PARAMETERS' if self.formula else 'ADJUST_PID') if chosen else 'OBSERVE',
                    parameters=params, source=source, fallback_used=source != 'model', analysis_summary=summary,
                    changes=chosen['changes'] if chosen else {},
                    guardrail_notes=chosen['notes'] if chosen else [])

    def report(self):
        return dict(model_calls=self.calls, model_suspended=self.blocked, stop_reason=self.stop_reason, cold_rollouts=self.rollouts,
                    decisions=self.history)
