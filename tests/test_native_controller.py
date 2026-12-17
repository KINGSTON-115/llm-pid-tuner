"""Differential tests for the optional PyO3 extension; no device or model calls."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from core.controller_catalog import TEMPLATE_IDS, template
from core.controller_formula import ControllerFormula
from desktop import native_controller as native
from desktop.preview import replay_metrics, rollout
from sim.formula_model import FormulaHeatingSimulator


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
    assert native._load_kernel() is module.FixedController
    monkeypatch.setenv('LLM_PID_DISABLE_NATIVE', '1')
    assert native._load_kernel() is None


def test_fallback_is_whole_rollout_and_initializers_stay_lazy(monkeypatch):
    constructor = Mock(side_effect=AssertionError('must not create a partial program'))
    monkeypatch.setattr(native, '_KERNEL', constructor)
    for eq in ('u = 2 + sin(time)', 'u = delay(u, 1 / (0.2 - time))'):
        model = formula(eq)
        assert len(rollout(200., {}, model)) == 301
    # The procedural PID and live simulator must not depend on the extension.
    assert len(rollout(200., dict(p=1., i=.1, d=.05))) == 301
    sim = FormulaHeatingSimulator(formula('u = error'))
    sim.compute_pid()
    assert sim.pwm == 180.
    with pytest.raises(ValueError, match='cannot supply'):
        rollout(200., {}, formula('u = velocity'))
    constructor.assert_not_called()


def test_cancellation_still_checked_at_each_step(monkeypatch):
    step = Mock(return_value=20.)
    monkeypatch.setattr(native, '_KERNEL', lambda *_: SimpleNamespace(step=step))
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
        with patch.object(FormulaHeatingSimulator, 'compute_pid', side_effect=AssertionError('unexpected fallback')):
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
        native._KERNEL([0., 0., 0., 0., .2, 0.], [('add', 5, 1, 99, 0)], 5)
