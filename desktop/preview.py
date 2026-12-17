"""Private thermal rollouts. No live state, telemetry events, device or model calls."""
from statistics import mean

from core.buffer import AdvancedDataBuffer
from core.env import controller_requests_abort
from desktop.experiments import lab
from desktop.native_controller import fixed_controller
from sim.formula_model import FormulaHeatingSimulator
from sim.model import CONTROL_INTERVAL, HeatingSimulator, INITIAL_TEMP

SECONDS = 60
SEEDS = (11, 29, 47)  # Held out from search and preview.


def rollout(target, parameters, formula=None, seed=0, controller=None, *, cooling_step=None):
    kernel = None
    if formula is None:
        sim = HeatingSimulator(kp=parameters['p'], ki=parameters['i'], kd=parameters['d'], random_seed=seed)
    else:
        sim = FormulaHeatingSimulator(formula, random_seed=seed)
        sim.parameters = dict(parameters)
        kernel = fixed_controller(formula, sim.parameters)
    sim.set_setpoint(target)
    points = [sim.get_data()]
    for _ in range(round(SECONDS / CONTROL_INTERVAL)):
        if controller_requests_abort(controller):
            raise InterruptedError('Replay cancelled')
        if cooling_step and sim.step_count == round(cooling_step['time_s'] / CONTROL_INTERVAL):
            sim.cooling_coeff *= cooling_step['factor']
        if kernel is None:
            sim.compute_pid()
        else:
            sim.pwm = kernel.step(sim.setpoint, sim.temp, sim.timestamp / 1000.)
        sim.update()
        points.append(sim.get_data())
    return points


def preview_response(setpoint, kp, ki, kd, formula=None):
    params = formula.initial_parameters if formula else dict(p=kp, i=ki, d=kd)
    points = rollout(setpoint, params, formula)[1:]
    data = AdvancedDataBuffer(len(points))
    for sample in points:
        data.add(sample)
    return points, data.calculate_advanced_metrics()


def replay_metrics(target, parameters, formula=None, seed=0, controller=None, *, cooling_step=None):
    points = rollout(target, parameters, formula, seed, controller, cooling_step=cooling_step)
    # Same time weighting, tail and step-amplitude overshoot as Compare runs.
    samples = [dict(time_s=p['timestamp']/1000, input=p['input'], setpoint=target, pwm=p['pwm']) for p in points]
    m = lab.metrics(samples)
    return dict(mae=m['mae'], tail=m['tail_mae'], overshoot=m['overshoot_percent'],
                settle=m['settling_time_s'], variation=sum(abs(b['pwm']-a['pwm']) for a, b in zip(points[1:], points[2:])))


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
