"""Differential tests for the optional PyO3 extension; no device or model calls."""
import math
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from core.controller_catalog import TEMPLATE_IDS, template
from core.controller_formula import ControllerFormula
from desktop import native_controller as native
from desktop.preview import replay_metrics, rollout, screen_candidates
from desktop.thermal_harness import ThermalHarness
from sim.formula_model import FormulaHeatingSimulator
from sim.model import HeatingSimulator
from sim.runtime import SimulationController


requires_native = pytest.mark.skipif(native._KERNEL is None, reason='optional llm-pid-kernel not installed')


def formula(equations, **kw):
    return ControllerFormula(dict(equations=equations, **kw))


def test_missing_incompatible_and_disabled_extensions_use_python(monkeypatch):
    monkeypatch.delenv('LLM_PID_DISABLE_NATIVE', raising=False)
    monkeypatch.setitem(sys.modules, '_llm_pid_kernel', None)
    assert native._load_kernel() is None
    module = SimpleNamespace(API_VERSION=999, FixedController=object())
    monkeypatch.setitem(sys.modules, '_llm_pid_kernel', module)
    assert native._load_kernel() is None
    module.API_VERSION = 1
    assert native._load_kernel() is None
    module.API_VERSION = 2
    assert native._load_kernel() is None
    module.ThermalReplay = object()
    assert native._load_kernel() is module
    monkeypatch.setenv('LLM_PID_DISABLE_NATIVE', '1')
    assert native._load_kernel() is None


def test_fallback_is_whole_rollout_and_initializers_stay_lazy(monkeypatch):
    constructor = Mock(side_effect=AssertionError('must not create a partial program'))
    monkeypatch.setattr(native, '_KERNEL', SimpleNamespace(FixedController=constructor, ThermalReplay=constructor))
    for eq in ('u = 2 + sin(time)', 'u = delay(u, 1 / (0.2 - time))'):
        model = formula(eq)
        assert len(rollout(200., {}, model)) == 301
    # Live simulation must not depend on the extension.
    sim = FormulaHeatingSimulator(formula('u = error'))
    sim.compute_pid()
    assert sim.pwm == 180.
    with pytest.raises(ValueError, match='cannot supply'):
        rollout(200., {}, formula('u = velocity'))
    constructor.assert_not_called()


def test_cancellation_still_checked_at_each_step(monkeypatch):
    step = Mock(return_value=20.)
    monkeypatch.setattr(native, '_KERNEL', SimpleNamespace(FixedController=lambda *_: SimpleNamespace(step=step)))
    controller = SimpleNamespace(wait_while_paused=Mock(side_effect=[True, True, False]))
    with pytest.raises(InterruptedError):
        rollout(200., {}, formula('u = error'), controller=controller)
    assert step.call_count == 2


@requires_native
@pytest.mark.parametrize('law', TEMPLATE_IDS)
def test_every_template_matches_reference_samples_and_metrics(law):
    model = ControllerFormula(template(law))
    params = model.initial_parameters
    assert native.fixed_controller(model, params) is not None
    for target, seed, disturbance in [(200., 0, None), (120., 29, dict(time_s=30., factor=1.3))]:
        args = (target, params, model, seed)
        with patch.object(native, '_KERNEL', None):
            reference = rollout(*args, cooling_step=disturbance)
            expected = replay_metrics(*args, cooling_step=disturbance)
        with patch.object(HeatingSimulator, 'update', side_effect=AssertionError('unexpected fallback')):
            assert rollout(*args, cooling_step=disturbance) == reference
            assert replay_metrics(*args, cooling_step=disturbance) == expected


@requires_native
@pytest.mark.parametrize('eq', [
    'u = delay(u) + drive\ndrive = 15 - time',
    'u = delay(delay(input, 3), 7) + derivative(derivative(input))',
    'u = clip(lowpass(integral(error), .5), 0, 22) + delay(u / 2)',
    'u = max(1, -error, min(2, 10, abs(+input))) + dt + time',
    'u = delay(other, input) + 1\nother = u + delay(other)',
])
def test_custom_graph_matches_reference_with_output_clipping(eq):
    model = formula(eq, output_limits=[1., 37.])
    assert native.fixed_controller(model, {}) is not None
    actual = rollout(100., {}, model, seed=11)
    with patch.object(native, '_KERNEL', None):
        assert actual == rollout(100., {}, model, seed=11)


@requires_native
@pytest.mark.parametrize('eq', ['u = 3 / 0', 'u = lowpass(input, 0)', 'u = clip(error, 5, 3)',
                                'u = input ** 17', 'u = 1e300 * input ** 10', 'u = (-1)**.5'])
def test_rejects_invalid_controller_arithmetic(eq):
    model = formula(eq)
    assert native.fixed_controller(model, {}) is not None
    with pytest.raises(ValueError):
        rollout(100., {}, model)
    with patch.object(native, '_KERNEL', None), pytest.raises(ValueError):
        rollout(100., {}, model)


@requires_native
def test_failed_step_does_not_commit_state_and_indices_are_checked():
    kernel = native.fixed_controller(formula('u = integral(input) + 1 / error'), {})
    assert kernel.step(11., 10., 0.) == 3.
    with pytest.raises(ValueError):
        kernel.step(10., 10., .2)
    assert kernel.step(11., 10., .4) == 5.
    with pytest.raises(ValueError):
        native._KERNEL.FixedController([0., 0., 0., 0., .2, 0.], [('add', 5, 1, 99, 0)], 5, 0)


@requires_native
@pytest.mark.parametrize('target,seed,at', [(20., 0, 0.), (5., 11, 59.8), (170., 47, 60.), (130., -8, 13.7)])
def test_plain_pid_trace_and_metrics_match_reference_without_per_step_python(target, seed, at):
    args = (target, dict(p=.43, i=.21, d=.017), None, seed, SimulationController())
    cooling = dict(time_s=at, factor=1.4)
    with patch.object(native, '_KERNEL', None):
        expected = rollout(*args, cooling_step=cooling)
        metrics = replay_metrics(*args, cooling_step=cooling)
    with patch.object(HeatingSimulator, 'update', side_effect=AssertionError('unexpected fallback')):
        assert rollout(*args, cooling_step=cooling) == expected
        with patch.object(HeatingSimulator, 'get_data', side_effect=AssertionError('unnecessary sample dict')):
            assert replay_metrics(*args, cooling_step=cooling) == metrics


@requires_native
@pytest.mark.parametrize('law', [None, *TEMPLATE_IDS])
def test_batched_forecasts_preserve_order_and_do_not_share_state(law):
    model = ControllerFormula(template(law)) if law else None
    start = model.initial_parameters if model else dict(p=1., i=.1, d=.05)
    key = next(iter(start))
    rows = [{**start, key: start[key] * scale} for scale in (1.1, .9, .8, 1., 1.2, 1.1)]
    rows[2] = dict(reversed(list(rows[2].items())))
    with patch.object(native, '_KERNEL', None):
        expected = [replay_metrics(180., params, model) for params in rows]
    with patch('desktop.preview.replay_metrics', side_effect=AssertionError('not batched')):
        assert screen_candidates(180., rows, model, SimulationController()) == expected
        assert screen_candidates(180., rows[::-1], model, None) == expected[::-1]


def test_bad_candidate_does_not_poison_other_forecasts_or_mask_single_replay_errors():
    model = formula('u = error / scale', parameters={'scale': dict(value=1., min=0., max=4., max_step=1.)})
    bad, good = dict(scale=0.), dict(scale=1.)
    expected = replay_metrics(120., good, model)
    with pytest.raises(ValueError):
        replay_metrics(120., bad, model)
    assert screen_candidates(120., [bad, good, good, bad], model, None) == [None, expected, expected, None]


def test_cache_only_screens_new_unique_projected_parameters():
    harness = ThermalHarness(None, SimulationController())
    harness.target = 200.
    a, b = dict(p=1., i=.1, d=.05), dict(p=1., i=.15, d=.05)
    with patch('desktop.thermal_harness.screen_candidates', wraps=screen_candidates) as screen:
        x, y, z = harness._forecasts([a, b, a])
        assert screen.call_args.args[1] == [a, b]
        assert x == z and x != y
        assert harness._forecasts([b, a]) == [y, x]
        assert screen.call_count == 1 and harness.rollouts == 2


@pytest.mark.parametrize('stop', [False, True])
def test_large_search_batches_preserve_order_or_discard_all_on_stop(monkeypatch, stop):
    ctl = SimulationController()
    harness = ThermalHarness(None, ctl)
    harness.target = 200.

    sizes = []

    def interrupt(rows, screen):
        sizes.append(len(rows))
        if stop and len(sizes) == 2:
            ctl.stop()
        return [(row[0], 2., 3., 4., 5.) for row in rows]

    replay = SimpleNamespace(metrics=interrupt)
    monkeypatch.setattr(native, '_KERNEL', SimpleNamespace(ThermalReplay=lambda *_: replay))
    candidates = [dict(p=float(i), i=.1, d=.05) for i in range(50)]
    if stop:
        with pytest.raises(InterruptedError):
            harness._forecasts(candidates)
        assert sizes == [24, 24] and not harness.cache and not harness.history and not harness.rollouts
    else:
        assert [m['mae'] for m in harness._forecasts(candidates)] == list(range(50))
        assert sizes == [24, 24, 2]


@requires_native
def test_guard_inputs_and_compensated_sum_for_newer_python():
    ctor = native._KERNEL.ThermalReplay
    args = (130., .2, (20., 20., 300., .5, .05))
    with pytest.raises(ValueError):
        ctor(*args, [], None, None, False)
    replay = ctor(*args, [0.] * 297, None, None, True)
    row = [1., .1, .05]
    with pytest.raises(ValueError):
        replay.metrics([row] * 25, True)
    with pytest.raises(ValueError):
        replay.trace(row[:2])
    trace = replay.trace(row)
    samples = [dict(time_s=(i*200)/1000, input=y, setpoint=130., pwm=u) for i, (y, u) in enumerate(trace)]
    from desktop.experiments import lab
    with patch.object(lab, 'sum', math.fsum, create=True):
        ref = lab.metrics(samples)
    variation = math.fsum(abs(b[1]-a[1]) for a, b in zip(trace[1:], trace[2:]))
    assert replay.metrics([row], False)[0] == (ref['mae'], ref['tail_mae'], ref['overshoot_percent'],
                                               ref['settling_time_s'], variation)
