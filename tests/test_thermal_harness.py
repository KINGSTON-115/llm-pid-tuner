"""End-to-end desktop decision tests: real prompts, parser, accounting; no remote API."""
import json
from unittest.mock import Mock, patch

import pytest

from core.config import CONFIG, DEFAULT_CONFIG
from core.controller_catalog import template, TEMPLATE_IDS
from core.controller_formula import ControllerFormula
from desktop.measured import MeasuredAdvisor
from desktop.preview import SEEDS, preview_response, replay_metrics, verify_result, verify_robust
from desktop.session import DesktopSession, RunOptions
from desktop.thermal_harness import CHALLENGES, ThermalHarness, _joint_patches, _proposals
from llm.client import LLMTuner
from llm.providers import BaseLLMProvider
from pid_safety import get_pid_limits
from sim.runtime import drain_event_queue, SimulationController


@pytest.fixture(autouse=True)
def defaults():
    with patch.dict(CONFIG, {**DEFAULT_CONFIG, 'CSV_EXPORT_PATH': '', 'LLM_PROVIDER': 'openai'}, clear=True):
        yield


class ScriptedProvider(BaseLLMProvider):
    def __init__(self, answer):
        super().__init__('test', 'https://test.invalid', 'test', 5)
        self.calls = []
        self.answer = answer

    def execute_request(self, **kwargs):
        messages = kwargs['openai_msgs']
        self.calls.append(messages)
        self.usage_final = True
        self.last_usage = {'input_tokens': 100, 'output_tokens': 10}
        kwargs['on_chunk'](self.answer)


def simulate(spec, answer, rounds=8, prescreen=True, robust=False):
    provider = ScriptedProvider(answer)
    session = DesktopSession(RunOptions(strategy='ai', controller_spec=spec, local_search=prescreen, robust_search=robust,
                                        rounds=rounds, samples=100, speed=50))
    with patch.object(LLMTuner, '_initialize_provider', return_value=provider), patch.object(session.controller.stop_event, 'wait'):
        session._run()
    events = drain_event_queue(session.events)
    result = events[-1]['result']
    assert result['completed_reason'] != 'error', result
    assert len([e for e in events if e['type'] == 'sample']) == result['rounds_completed'] * 100
    assert result['decision_requests'] == result['llm_usage']['logical_requests'] == len(provider.calls)
    assert result['llm_usage']['reported_tokens']['input_tokens'] == len(provider.calls) * 100
    return result, provider.calls


@pytest.mark.parametrize('name', TEMPLATE_IDS)
def test_catalog_isolated_reproducible_and_tunable(name):
    spec = template(name)
    f = ControllerFormula(spec)
    a, _ = preview_response(200., 1., .1, .05, f)
    b, _ = preview_response(200., 1., .1, .05, f)
    assert a == b and all(0 <= p['pwm'] <= 255 for p in a)
    if name == 'classic':
        baseline, _ = preview_response(200., 1., .1, .05)
        assert [p['input'] for p in a] == pytest.approx([p['input'] for p in baseline])
    result, calls = simulate(spec, '```json\n{"pick":1,"analysis_summary":"A"}\n```')
    assert 1 <= len(calls) <= 4
    assert result['final_parameters_verified'] and len(result['replay']['trials']) == 3
    assert result['harness']['decisions'][0]['source'] == 'model'
    assert result['replay']['after']['mae'] < result['replay']['before']['mae']
    assert all(sum(len(m['content']) for m in call) < 4000 for call in calls)
    packet = json.loads(calls[0][1]['content'])
    assert packet['forecast'] and packet['choices'][0]['pick'] == 1
    assert packet['live']['input_pwm'] and packet['equation'] == spec['equations']
    assert not set(packet['locked']).intersection(packet['bounds'])
    spec['parameters'].clear()
    assert template(name)['parameters']


@pytest.mark.parametrize('answer', ['not JSON', '{"parameters":{"oops":12}}', '{"parameters":{"wc":0.12}}', '{"pick":-1}'])
def test_bad_model_has_bounded_cost_and_cold_checked_fallback(answer):
    r, calls = simulate(template('ladrc'), answer, prescreen=False)
    assert len(calls) == 2 and r['harness']['stop_reason'] == 'ineffective'
    assert r['final_parameters']['b0'] == .1 and r['local_decisions'] > 0
    assert r['replay']['recommended']
    assert all(row['source'] != 'model' for row in r['harness']['decisions'])


def test_batch_and_locks_project_before_forecast_and_no_unmeasurable_final_request():
    r, calls = simulate(template('ladrc'), '{"candidates":[{"wc":0.04},{"wc":"50","b0":0.2},{"wc":false}]}', rounds=2, prescreen=False)
    assert len(calls) == 1 and r['guardrail_count'] == 1
    assert r['final_parameters']['wc'] == pytest.approx(.17) and r['final_parameters']['b0'] == .1
    assert r['harness']['decisions'][0]['forecast'] == replay_metrics(200.,r['final_parameters'],ControllerFormula(template('ladrc')))
    assert r['replay']['recommended']
    assert simulate(template('ladrc'), 'invalid', rounds=1)[1] == []


def test_locked_no_request_even_with_model_and_invalid_lock_rejected():
    spec = template('incremental')
    for p in spec['parameters'].values():
        p['locked'] = True
    r, calls = simulate(spec, '{"pick":1}', rounds=3)
    assert calls == [] and r['final_parameters'] == ControllerFormula(spec).initial_parameters
    assert not r['replay']['recommended']
    spec['parameters']['Kp']['locked'] = 'false'
    with pytest.raises(ValueError):
        ControllerFormula(spec)


def test_default_pid_uses_model_then_checks_cold_start_and_never_cycles():
    r, calls = simulate(None, '{"pick":1}', rounds=14)
    assert 1 <= len(calls) <= 6 and r['final_pid_verified']
    assert r['replay']['after']['mae'] < r['replay']['before']['mae']
    chosen = [tuple(row['accepted'].items()) for row in r['harness']['decisions'] if row['source'] != 'hold']
    assert len(chosen) == len(set(chosen))


def test_observe_holds_even_if_it_contains_desirable_parameters():
    result, calls = simulate(None, '{"tuning_action":"OBSERVE","p":2,"status":"DONE"}', rounds=10)
    assert len(calls) == 2 and result['final_pid'] == RunOptions().pid
    assert result['harness']['stop_reason'] == 'observe' and not result['converged']


def test_independent_replay_catches_increased_overshoot_despite_lower_error():
    formula = ControllerFormula(template('incremental'))
    start = dict(formula.initial_parameters, Kd=0.)
    result = verify_result(200., start, dict(start, Ki=.15), formula, 1.)
    assert result['after']['mae'] < result['before']['mae']
    assert 'overshoot' in result['issues'] and not result['recommended']
    assert not verify_result(20., start, start, formula, 1.)['recommended']


def test_contract_rejects_unknowns_nonfinite_values_and_ambiguous_picks():
    for reply in ({'parameters': {'x': 1, 'extra': 1}}, {'pick': True}, {'parameters': {'x':'NaN'}},
                  {'parameters': {'x': True}}, {'parameters': {'x': 1}, 'tuning_action':'RUN'}):
        assert not _proposals(reply, [{'changes': {'x':1}}], {'x':0})


def test_cancel_during_request_never_changes_parameters():
    ctl = SimulationController()
    harness = ThermalHarness(None, ctl, prescreen=False)
    tuner = Mock()
    tuner.analyze.side_effect = lambda *a, **k: (ctl.stop() or {'p':1.2})
    points, metrics = preview_response(200., 1., .1, .05)
    result = harness.decide(RunOptions().pid, points, metrics, 1, tuner, lambda:None, set())
    assert result['tuning_action'] == 'OBSERVE' and harness.history == []


def test_external_rejects_reversals_and_invalid_output_without_fabricated_gains():
    client = Mock(permanent_failure=False)
    client.analyze.side_effect = [{'p':2., 'i':.1, 'd':.05}, None]
    policy = MeasuredAdvisor(client)
    context = dict(measured_gains=[RunOptions().pid], rejected_gains=[[dict(RunOptions().pid,p=2.)]],
                   pid_limits=get_pid_limits('hardware'))
    for _ in range(2):
        result = policy.analyze('data','history',tuning_mode='generic',prompt_context=context)
        assert result['tuning_action'] == 'OBSERVE' and 'p' not in result
    assert policy.suspended and 'thermal_contract' not in client.analyze.call_args.kwargs['prompt_context']


def test_external_valid_dual_and_named_controller_decisions_stay_distinct():
    client = Mock(permanent_failure=False)
    policy = MeasuredAdvisor(client)
    pair = dict(controller_1=dict(p=1.2,i=.1,d=.05), controller_2=RunOptions().pid, tuning_action='ADJUST_PID')
    client.analyze.return_value = pair
    context = dict(measured_gains=[RunOptions().pid, RunOptions().pid], rejected_gains=[],
                   pid_limits=get_pid_limits('hardware'), controller_count=2)
    assert policy.analyze('x','y',tuning_mode='generic',prompt_context=context) == pair
    client.analyze.return_value = {'parameters': {'wc': .2}}
    f = ControllerFormula(template('ladrc'))
    policy = MeasuredAdvisor(client, f)
    context = dict(controller_formula=f.describe(), current_parameters=f.initial_parameters)
    assert policy.analyze('x','y',tuning_mode='simulink',prompt_context=context) == client.analyze.return_value
    context['rejected_parameters'] = [f.project(f.initial_parameters, {'wc':.2})[0]]
    assert policy.analyze('x','y',tuning_mode='simulink',prompt_context=context)['tuning_action'] == 'OBSERVE'
    client.analyze.return_value = {'parameters': {'b0':.15}}
    assert policy.analyze('x','y',tuning_mode='simulink',prompt_context=context)['tuning_action'] == 'OBSERVE'


def test_change_of_target_clears_candidate_memory_and_old_evidence():
    harness = ThermalHarness(None, SimulationController(), prescreen=False)
    tuner = Mock(permanent_failure=False)
    tuner.analyze.return_value = {'p':1.2}
    for index, target in enumerate((150., 200.), 1):
        points, metrics = preview_response(target, 1., .1, .05)
        result = harness.decide(RunOptions().pid, points, metrics, index, tuner, lambda:None, set())
        assert result['parameters']['p'] == pytest.approx(1.2)
        assert not json.loads(tuner.analyze.call_args.args[0])['recent']
    assert len(harness.history) == 2


def test_all_holdout_trials_must_pass():
    f = ControllerFormula(template('ladrc'))
    base = {'mae':30., 'tail':1., 'overshoot':.5, 'settle':40., 'variation':60.}
    improved = dict(base,mae=20.)
    with patch('desktop.preview.replay_metrics', side_effect=[base,improved,base,improved,base,dict(improved,overshoot=1.2)]):
        report = verify_result(200., f.initial_parameters, dict(f.initial_parameters,wc=.17), f, 1.)
    assert report['after']['overshoot'] < 1 and not report['recommended']


def test_joint_search_rotates_unlocked_axes_and_refines_inside_original_step():
    current = dict.fromkeys('abcdefg', .9)
    grid = {k: dict(min=0., max=1., max_step=.2, locked=k == 'b') for k in current}
    rows = _joint_patches(current, grid, 1, 20)
    assert rows == _joint_patches(current, grid, 1, 20)
    assert set(rows[0]) == set('acde') and set(_joint_patches(current, grid, 2, 20)[0]) == set('fgac')
    for k in rows[0]:
        assert len({row[k] for row in rows}) == 20
        assert all(.7 <= row[k] <= 1. for row in rows)
    center = {**current, **rows[0]}
    fine = _joint_patches(current, grid, 1, 10, center=center, radius=.12, seed_offset=1000)
    assert all(row.keys() == rows[0].keys() for row in fine)
    assert all(.7 <= v <= 1. and abs(v - center[k]) <= .036 for row in fine for k, v in row.items())


def test_challenge_cache_is_isolated_and_stress_ranking_rejects_a_single_bad_peak():
    harness = ThermalHarness(None, SimulationController(), robust=True)
    harness.target = 200.
    baseline = dict(mae=12., tail=.3, overshoot=.1, settle=30., variation=20.)
    good = dict(baseline, mae=8.)
    current = {'p': 1.}
    keys = [(('p', p),) for p in (2., 3., 4.)]
    rows = {k: dict(forecast=good, worst_peak=.1, rank=i) for i, k in enumerate(keys)}
    weak = [baseline, good, dict(good, mae=11.), good]
    strong = [baseline, dict(good, overshoot=harness.limit + .01), good, good]
    with patch('desktop.thermal_harness.screen_candidates', side_effect=[[baseline], weak, strong]) as screen:
        harness._forecasts([current])
        accepted = harness._stress_test(current, rows)
        assert harness._forecasts([current], CHALLENGES[0]) == [baseline]
        assert screen.call_count == 3
        for call, (seed, time_s, factor) in zip(screen.call_args_list[1:], CHALLENGES):
            assert call.args[1] == [current, *map(dict, keys)]
            assert call.kwargs == dict(seed=seed, cooling_step=dict(time_s=time_s, factor=factor))
    assert keys[0] not in accepted and accepted[keys[2]]['rank'] < accepted[keys[1]]['rank']


def test_robust_holdouts_are_independent_and_never_hide_a_failed_case():
    before = dict(mae=12., tail=.3, overshoot=.1, settle=30., variation=20.)
    after = dict(before, mae=8.)
    results = [before, after] * 3 + [ValueError('bad formula')] + [before, after] * 2 + [before, dict(after, tail=1.)]
    with patch('desktop.preview.replay_metrics', side_effect=results):
        replay = verify_robust(200., {'p': 1.}, {'p': 2.}, None, 1.)
    cases = replay['scenarios']
    assert cases['normal']['recommended'] and replay['after'] == cases['normal']['after']
    assert not replay['recommended'] and replay['issues'] == ['invalid', 'tail']
    assert cases['stronger']['issues'] == ['invalid'] and cases['weaker']['issues'] == ['tail']
    assert not set(SEEDS).intersection(seed for seed, _, _ in CHALLENGES)
    assert all(at != 30 for _, at, _ in CHALLENGES)
    with patch('desktop.preview.verify_result', side_effect=InterruptedError), pytest.raises(InterruptedError):
        verify_robust(200., {}, {}, None, 1.)


def test_robust_offline_classic_uses_no_model_and_checks_three_scenarios():
    session = DesktopSession(RunOptions(robust_search=True, rounds=2))
    with patch.object(session.controller.stop_event, 'wait'), patch('desktop.session.LLMTuner') as model:
        session._run()
    model.assert_not_called()
    result = drain_event_queue(session.events)[-1]['result']
    assert result['final_pid_verified'] and result['harness']['model_calls'] == 0
    cases = result['replay']['scenarios']
    assert [c['cooling_step'] for c in cases.values()] == [None, dict(time_s=30., factor=1.3), dict(time_s=30., factor=.8)]
    assert all(tuple(t['seed'] for t in c['trials']) == SEEDS for c in cases.values())
    assert result['replay']['recommended'] == all(c['recommended'] for c in cases.values())


def test_robust_model_gets_only_shortlist_and_observe_still_wins():
    result, calls = simulate(template('ladrc'), '{"tuning_action":"OBSERVE"}', rounds=2, prescreen=False, robust=True)
    assert len(calls) == 1
    packet = json.loads(calls[0][1]['content'])
    assert 1 <= len(packet['choices']) <= 3 and 'b0' in packet['locked']
    for choice in packet['choices']:
        assert 'b0' not in choice['changes']
        assert choice['forecast']['overshoot'] <= choice['worst_overshoot_percent'] <= packet['overshoot_limit']
    assert result['final_parameters'] == packet['current'] and not result['replay']['recommended']


@pytest.mark.parametrize('mode', ['hardware', 'simulink'])
def test_robust_cannot_run_on_external_equipment(mode):
    RunOptions(mode=mode, strategy='ai').validate()
    with pytest.raises(ValueError):
        RunOptions(mode=mode, strategy='ai', robust_search=True).validate()


def test_robust_refines_once_and_rechecks_model_changes_before_accepting():
    harness = ThermalHarness(None, SimulationController(), robust=True)
    harness.fast = False
    pid = RunOptions().pid
    points, metrics = preview_response(200., pid['p'], pid['i'], pid['d'])
    tuner = Mock(permanent_failure=False, budget_exhausted=False)
    tuner.analyze.return_value = {'p': 1.1234567}
    base = dict(mae=12., tail=.3, overshoot=.1, settle=30., variation=20.)

    challenged = []

    def screen(target, candidates, formula, controller, **scenario):
        if scenario:
            challenged.append(candidates)
        # Only the model patch improves the normal response; it overshoots when disturbed.
        return [dict(base, mae=8., overshoot=2. if scenario else .1) if p['p'] == 1.1234567 else base
                for p in candidates]

    with patch('desktop.thermal_harness.screen_candidates', side_effect=screen), \
            patch('desktop.thermal_harness._joint_patches', wraps=_joint_patches) as search:
        decision = harness.decide(pid, points, metrics, 1, tuner, lambda: None, set())
    assert challenged == [[pid, dict(pid, p=1.1234567)]] * 2
    assert search.call_count == 2 and search.call_args.kwargs['center'] == pid
    assert search.call_args.kwargs['radius'] < 1.
    assert decision['tuning_action'] == 'OBSERVE' and decision['parameters'] == pid
    assert harness.calls == 1 and harness.misses == 1
