"""One bounded model turn, then deterministic screening on the known thermal plant.

Nothing here is used to predict external equipment. The live tuning engines retain
ownership of measurement, rollback, stopping, and writes.
"""
import json
import random
from math import isfinite

from core.config import CONFIG
from core.controller_formula import finite
from core.env import controller_requests_abort
from core.local_search import candidate_grid, parameter_signature
from desktop.preview import can_batch, screen_candidates
from pid_safety import apply_pid_guardrails, get_pid_limits
from sim.model import CONTROL_INTERVAL, INITIAL_TEMP


# Search scenarios never use the independent verification seeds or step time.
CHALLENGES = ((71, 36., .8), (83, 27., 1.3))
BROAD_SEARCH = 240
REFINE_SEARCH = 96
SHORTLIST = 23


def _joint_patches(current, grid, index, count, *, center=None, radius=1., seed_offset=0):
    """Stratify each unlocked parameter across its feasible local interval.

    Different permutations try joint moves, unlike independent coordinate steps.
    Rotate groups of four on larger custom graphs and never mutate the plant RNG.
    """
    keys = [k for k in current if not grid[k].get('locked')]
    if not keys or count <= 0:
        return []
    offset = (index - 1) * 4 % len(keys)
    rng = random.Random(index + seed_offset)
    patches = [{} for _ in range(count)]
    for key in (keys[offset:] + keys[:offset])[:4]:
        bound = grid[key]
        low = max(bound['min'], current[key] - bound['max_step'])
        high = min(bound['max'], current[key] + bound['max_step'])
        if not isfinite(high - low) or high <= low:
            continue
        if center is not None:
            span = (high - low) * radius
            low, high = max(low, center[key] - span), min(high, center[key] + span)
        strata = list(range(count))
        rng.shuffle(strata)
        for patch, i in zip(patches, strata):
            patch[key] = low + (high - low) * ((i + .5) / count)
    return patches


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
    def __init__(self, formula, controller, *, offline=False, prescreen=True, robust=False):
        self.formula, self.controller = formula, controller
        self.offline, self.prescreen, self.robust = offline, prescreen or robust, robust
        self.history, self.cache, self.tried = [], {}, set()
        self.fast = robust and can_batch(formula, controller)
        self.target_start = self.target_calls = self.holds = 0
        self.stop_reason = None
        self.target = None
        self.calls = self.misses = self.next_call = self.rollouts = 0
        self.blocked = False
        self.limit = CONFIG['GOOD_ENOUGH_OVERSHOOT']
        self.pid_limits = get_pid_limits('python_sim')

    def _forecasts(self, candidates, challenge=None):
        # Filter duplicates and cache hits before running the native batch. Keep
        # projection order for score ties, regardless of worker completion order.
        keys = [(challenge, parameter_signature(p)) for p in candidates]
        missing = {k: p for k, p in zip(keys, candidates) if k not in self.cache}
        if missing:
            scenario = {}
            if challenge:
                seed, at, factor = challenge
                scenario = dict(seed=seed, cooling_step=dict(time_s=at, factor=factor))
            scores = screen_candidates(self.target, list(missing.values()), self.formula, self.controller, **scenario)
            self.rollouts += len(missing)
            for key, score in zip(missing, scores):
                self.cache[key] = score if score and isfinite(_score(score)) else None
        return [self.cache[k] for k in keys]

    def _stress_test(self, current, rows):
        # Compare the short list to the same baseline under the same disturbances.
        # Both model proposals and locally generated ones must pass these checks.
        limit = SHORTLIST if self.fast else 4
        order = sorted(rows, key=lambda key: rows[key]['rank'])[:limit]
        if not order:
            return {}
        cases = [self._forecasts([current, *map(dict, order)], challenge) for challenge in CHALLENGES]
        if any(case[0] is None for case in cases):
            return {}
        # If the initial response already violates the peak limit, first bring
        # every peak inside it. Allow a slower tail only within the settling
        # band, and never increase the worst-case score in this recovery mode.
        recovery = any(case[0]['overshoot'] is not None and case[0]['overshoot'] > self.limit for case in cases)
        band = .02 * abs(self.target - INITIAL_TEMP)
        worst = max(_score(case[0]) for case in cases)
        passed = {}
        for i, key in enumerate(order, 1):
            row = rows[key]
            for case in cases:
                base, score = case[0], case[i]
                if score is None or score['overshoot'] is None or score['overshoot'] > self.limit:
                    break
                tail_limit = base['tail'] * 1.1 + .2
                if (score['tail'] > (max(band, tail_limit) if recovery else tail_limit)
                        or _score(score) > (worst if recovery else _score(base) * 1.02 + .02)):
                    break
                row['rank'] = max(row['rank'], _score(score))
                row['worst_peak'] = max(row['worst_peak'], score['overshoot'])
            else:
                # A single fast rise should not outweigh a persistent error on
                # a different plant. Count the worst tail separately from MAE.
                worst_tail = max(row['forecast']['tail'], *(case[i]['tail'] for case in cases))
                row['rank'] += row['worst_peak'] + 2 * worst_tail
                passed[key] = row
        return passed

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
        if self.robust:
            # Up to 500 rounds: keep only this round's search and challenge cache.
            self.cache.clear()
        self.tried.add(parameter_signature(current))
        bounds = self._bounds(current)
        base, = self._forecasts([current])
        eligible = {}

        def consider(patches, source):
            if base is None:
                return []
            pending = []
            rows = {}
            for patch in patches:
                params, notes = self._project(current, patch)
                key = parameter_signature(params)
                if key not in self.tried and key not in rejected:
                    pending.append((key, params, notes))
            scores = self._forecasts([params for _, params, _ in pending])
            for (key, params, notes), m in zip(pending, scores):
                if not m or m['overshoot'] is None or m['overshoot'] > (.65 if self.robust else .8) * self.limit:
                    continue
                if m['tail'] > base['tail'] * 1.1 + .2 or _score(m) >= _score(base) - max(.02, .005 * _score(base)):
                    continue
                changes = {k: v for k, v in params.items() if v != current[k]}
                rows[key] = dict(changes=changes, forecast=m, source=source, notes=notes,
                                 rank=_score(m), worst_peak=m['overshoot'])
            if not self.robust:
                eligible.update(rows)
                return []
            eligible.update(self._stress_test(current, rows))
            return sorted(rows, key=lambda key: _score(rows[key]['forecast']))[:3]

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
            if self.robust:
                size = BROAD_SEARCH if self.fast else 24
                patches.extend(_joint_patches(current, grid, index, size - len(patches)))
            anchors = consider(patches, 'local')
            if self.robust and len(eligible) < 3 and base is not None:
                # Explore a smaller neighbourhood of promising nominal responses.
                # If not even one qualifies, shrink around the current point.
                centers = list(map(dict, anchors)) or [current]
                count = (REFINE_SEARCH if self.fast else 6) // len(centers)
                fine = []
                for i, center in enumerate(centers, 1):
                    fine.extend(_joint_patches(current, grid, index, count, center=center,
                                               radius=.12, seed_offset=1000 * i))
                consider(fine, 'local')

        def ranked():
            return sorted(eligible.values(), key=lambda row: row['rank'])

        ask = not self.offline and not self.blocked and index >= self.next_call
        if self.stop_reason == 'observe':
            return dict(tuning_action='OBSERVE', source='hold', analysis_summary='No validated improvement; holding parameters.')
        if self.prescreen or not ask:
            local()
        reply, hold, model_valid = None, False, False
        if ask and not controller_requests_abort(self.controller):
            choices = []
            for i, row in enumerate(ranked()[:3], 1):
                choice = dict(pick=i, changes=row['changes'], forecast=row['forecast'])
                if self.robust:
                    choice['worst_overshoot_percent'] = row['worst_peak']
                choices.append(choice)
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
        if controller_requests_abort(self.controller):
            raise InterruptedError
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
