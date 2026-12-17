"""Private thermal rollouts. No live state, telemetry events, device or model calls."""
from statistics import mean

from core.buffer import AdvancedDataBuffer
from core.env import controller_requests_abort
from desktop.experiments import lab
from desktop.native_controller import fixed_controller, thermal_replay
from sim.formula_model import FormulaHeatingSimulator
from sim.model import CONTROL_INTERVAL, HeatingSimulator, INITIAL_TEMP

SECONDS = 60
SEEDS = (11, 29, 47)  # Held out from search and preview.


def _check(controller):
    if controller_requests_abort(controller):
        raise InterruptedError('Replay cancelled')


class _Replay:
    """One isolated plant; share a fresh controller program and noise across candidates."""

    def __init__(self, target, parameters, formula, seed, controller, cooling_step):
        self.controller = controller
        self.cooling_step = cooling_step
        self.steps = round(SECONDS / CONTROL_INTERVAL)
        if formula is None:
            self.sim = HeatingSimulator(kp=parameters['p'], ki=parameters['i'], kd=parameters['d'], random_seed=seed)
            self.kernel = None
            self.names = ('p', 'i', 'd')
        else:
            self.sim = FormulaHeatingSimulator(formula, random_seed=seed)
            self.sim.parameters = dict(parameters)
            self.kernel = fixed_controller(formula, self.sim.parameters)
            self.names = tuple(formula.parameters)
        self.sim.set_setpoint(target)
        self.native = thermal_replay(self.sim, self.kernel, seed, self.steps, controller, cooling_step)

    def _row(self, parameters):
        return [parameters[k] for k in self.names]

    def scores(self, candidates, *, screen):
        # Check both sides of a bounded GIL-free call. A pause blocks publication;
        # a stop discards the entire batch before it can enter the decision cache.
        _check(self.controller)
        scores = self.native.metrics([self._row(p) for p in candidates], screen)
        _check(self.controller)
        keys = ('mae', 'tail', 'overshoot', 'settle', 'variation')
        return [dict(zip(keys, score)) if score is not None else None for score in scores]

    def points(self, parameters):
        sim = self.sim
        if self.native is not None:
            _check(self.controller)
            samples = self.native.trace(self._row(parameters))
            _check(self.controller)
            points = []
            for i, (sim.temp, sim.pwm) in enumerate(samples):
                sim.timestamp = i * int(CONTROL_INTERVAL * 1000)
                points.append(sim.get_data())
            return points

        points = [sim.get_data()]
        for _ in range(self.steps):
            _check(self.controller)
            if self.cooling_step and sim.step_count == round(self.cooling_step['time_s'] / CONTROL_INTERVAL):
                sim.cooling_coeff *= self.cooling_step['factor']
            if self.kernel is None:
                sim.compute_pid()
            else:
                sim.pwm = self.kernel.step(sim.setpoint, sim.temp, sim.timestamp / 1000.)
            sim.update()
            points.append(sim.get_data())
        return points


def rollout(target, parameters, formula=None, seed=0, controller=None, *, cooling_step=None):
    return _Replay(target, parameters, formula, seed, controller, cooling_step).points(parameters)


def preview_response(setpoint, kp, ki, kd, formula=None):
    params = formula.initial_parameters if formula else dict(p=kp, i=ki, d=kd)
    points = rollout(setpoint, params, formula)[1:]
    data = AdvancedDataBuffer(len(points))
    for sample in points:
        data.add(sample)
    return points, data.calculate_advanced_metrics()


def replay_metrics(target, parameters, formula=None, seed=0, controller=None, *, cooling_step=None):
    replay = _Replay(target, parameters, formula, seed, controller, cooling_step)
    if replay.native is not None:
        return replay.scores([parameters], screen=False)[0]
    points = replay.points(parameters)
    # Same time weighting, tail and step-amplitude overshoot as Compare runs.
    samples = [dict(time_s=p['timestamp']/1000, input=p['input'], setpoint=target, pwm=p['pwm']) for p in points]
    m = lab.metrics(samples)
    return dict(mae=m['mae'], tail=m['tail_mae'], overshoot=m['overshoot_percent'],
                settle=m['settling_time_s'], variation=sum(abs(b['pwm']-a['pwm']) for a, b in zip(points[1:], points[2:])))


def can_batch(formula, controller):
    """Only use a large search budget if this formula has a complete native path."""
    params = formula.initial_parameters if formula else dict(p=1., i=.1, d=.05)
    return _Replay(INITIAL_TEMP, params, formula, 0, controller, None).native is not None


def screen_candidates(target, candidates, formula, controller, *, seed=0, cooling_step=None):
    """Keep one program/noise stream per scenario, with cancellation between batches."""
    if not candidates:
        return []
    try:
        replay = _Replay(target, candidates[0], formula, seed, controller, cooling_step)
    except (ValueError, ArithmeticError):
        # A bad first parameter set must not prevent preparing the others.
        replay = None
    scores = []
    if replay is not None and replay.native is not None:
        for start in range(0, len(candidates), 24):
            scores.extend(replay.scores(candidates[start:start+24], screen=True))
        return scores
    for params in candidates:
        try:
            scores.append(replay_metrics(target, params, formula, seed, controller, cooling_step=cooling_step))
        except (ValueError, ArithmeticError):
            scores.append(None)
    return scores


def regressions(before, after, limit):
    issues = []
    if after['overshoot'] is None or after['overshoot'] > limit:
        issues.append('overshoot')
    if after['settle'] is None or (before['settle'] is not None and after['settle'] > before['settle'] * 1.1 + CONTROL_INTERVAL):
        issues.append('settle')
    for key in ('mae', 'tail'):
        if after[key] > before[key] * 1.05 + .1:
            issues.append(key)
    return issues


def verify_result(target, initial, final, formula, limit, controller=None, *, cooling_step=None):
    """Report holdout evidence separately from continuous measurement verification."""
    trials = []
    for seed in SEEDS:
        before, after = [replay_metrics(target, values, formula, seed, controller, cooling_step=cooling_step)
                         for values in (initial, final)]
        trials.append(dict(seed=seed, before=before, after=after, issues=regressions(before, after, limit)))
    issues = sorted({issue for trial in trials for issue in trial['issues']})

    def average(side):
        result = {}
        for key in trials[0][side]:
            values = [t[side][key] for t in trials]
            result[key] = mean(values) if None not in values else None
        return result

    before, after = average('before'), average('after')
    improved = any(after[k] < before[k] - .01 for k in ('mae', 'tail')) or (
        after['overshoot'] is not None and after['overshoot'] < before['overshoot'] - .01)
    return dict(target=target, start=INITIAL_TEMP, duration_s=SECONDS, dt=CONTROL_INTERVAL,
                initial=initial, final=final, overshoot_limit=limit, before=before, after=after,
                trials=trials, issues=issues, recommended=not issues and initial != final and improved)


def verify_robust(target, initial, final, formula, limit, controller=None):
    """Keep nominal curves for Compare, but never recommend a failed scenario."""
    scenarios = {}
    for name, factor in (('normal', None), ('stronger', 1.3), ('weaker', .8)):
        step = None if factor is None else dict(time_s=30., factor=factor)
        try:
            result = verify_result(target, initial, final, formula, limit, controller, cooling_step=step)
        except (ArithmeticError, ValueError):
            result = dict(recommended=False, issues=['invalid'])
        scenarios[name] = dict(result, cooling_step=step)
    _check(controller)
    return dict(scenarios['normal'], scenarios=scenarios,
                recommended=all(case['recommended'] for case in scenarios.values()),
                issues=sorted({issue for case in scenarios.values() for issue in case['issues']}))
