"""Desktop benchmark: shared real thermal engine, scripted provider boundary only."""
import csv
from copy import deepcopy
import json
from unittest.mock import patch

import pytest

from core.config import CONFIG, DEFAULT_CONFIG
from core.controller_catalog import TEMPLATE_IDS
from desktop.benchmark import (
    COOLING_STEP, Model, Plan, _changes, check_connection, export_report, run_benchmark,
)
from desktop.preview import rollout
from llm.client import LLMTuner
from llm.providers import BaseLLMProvider
from sim.runtime import SimulationController


@pytest.fixture(autouse=True)
def settings(tmp_path):
    with patch.dict(CONFIG, {**DEFAULT_CONFIG, 'CSV_EXPORT_PATH': str(tmp_path / 'live.csv'),
                             'LLM_API_BASE_URL': 'https://private.invalid/v1', 'LLM_API_KEY': 'sk-not-a-key',
                             'LLM_MODEL_NAME': 'private-model', 'BUFFER_SIZE': 7,
                             'GOOD_ENOUGH_AVG_ERROR': 999, 'REQUIRED_STABLE_ROUNDS': 1}, clear=True):
        yield
        assert not (tmp_path / 'live.csv').exists()


class Provider(BaseLLMProvider):
    def __init__(self, name, calls):
        super().__init__('test', 'https://test.invalid', name, 5)
        self.calls = calls

    def execute_request(self, **kwargs):
        self.calls.append(self.model)
        if self.model == 'rejected':
            exc = ValueError('private.invalid sk-not-a-key')
            exc.status_code = 401
            raise exc
        if self.model == 'retry' and self.include_stream_usage:
            exc = ValueError('unsupported stream_options')
            exc.status_code = 400
            raise exc
        if self.model != 'missing':
            self.usage_final = True
            self.last_usage = dict(input_tokens=100, output_tokens=20)
        kwargs['on_chunk']('garbage' if self.model == 'invalid' else '{"pick":1,"analysis_summary":"secret-reply"}')


@pytest.fixture
def calls(monkeypatch):
    calls = []
    monkeypatch.setattr(LLMTuner, '_initialize_provider', lambda client: Provider(client.model, calls))
    return calls


def test_offline_is_reproducible_and_private(calls):
    config = deepcopy(CONFIG)
    plan = Plan(('incremental',), rounds=6)
    report = run_benchmark(plan)
    assert report == run_benchmark(plan)
    assert config == CONFIG and not calls
    assert report['max_attempts'] == 0 and report['provider'] is None
    assert report['summary'][0]['success_rate'] == 1
    assert report['summary'][0]['convergence_rounds'] == 5
    for row in report['trials']:
        assert row['attempts'] == row['tokens'] == row['estimated_cost'] == 0
        assert row['seed'] not in report['holdout_seeds']
        assert len(row['replay']['trials']) == 3 and row['replay']['after'] != row['stress']['after']
        assert row['history'][0]['parameters'] == row['replay']['initial']
        assert row['history'][-1]['parameters'] == row['final']


def test_cooling_step_only_affects_held_out_second_half():
    parameters = dict(p=1., i=.1, d=.05)
    a = rollout(200, parameters, seed=47)
    b = rollout(200, parameters, seed=47, cooling_step=COOLING_STEP)
    index = next(i for i, point in enumerate(a) if point['timestamp'] == 30000)
    assert a[:index+1] == b[:index+1] and b[index+1]['input'] < a[index+1]['input']


def test_model_credit_usage_and_sanitized_exports(calls, tmp_path):
    plan = Plan(('incremental',), 6, models=(Model('pick', 2, 5), Model('invalid'), Model('missing', 2, 5)))
    report = run_benchmark(plan)
    baseline, pick, invalid, missing = report['summary']
    for i in (0, 4):
        rows = report['trials'][i:i+4]
        assert all(r['history'][0]['metrics'] == rows[0]['history'][0]['metrics'] for r in rows)
        assert len({(r['target'], r['seed']) for r in rows}) == 1
    assert pick['success_rate'] == baseline['success_rate'] == 1 and pick['mae_delta'] == 0
    assert invalid['local_only'] == 2 and invalid['replay_rate'] == 1 and invalid['success_rate'] == 0
    assert invalid['model_updates'] == 0 < invalid['local_updates']
    assert pick['requests'] == pick['attempts'] == calls.count('pick')
    assert pick['tokens'] == pick['requests'] * 120
    assert pick['estimated_cost'] == pytest.approx(pick['attempts'] * .0003)
    assert missing['tokens'] is missing['estimated_cost'] is invalid['estimated_cost'] is None
    for ext in ('csv', 'json'):
        path = tmp_path / ('out.'+ext)
        export_report(report, path)
        data = path.read_text(encoding='utf-8-sig')
        assert all(text not in data for text in ('private.invalid', 'sk-not-a-key', 'secret-reply', 'private-model'))
        if ext == 'csv':
            assert len(list(csv.DictReader(data.splitlines()))) == 8
        else:
            assert json.loads(data)['summary'] == report['summary']


@pytest.mark.parametrize('cap', (1, 2))
def test_attempt_ceiling_includes_compatibility_retries(cap, calls):
    plan = Plan(('incremental',), 6, attempt_limit=cap, models=(Model('retry', 2, 5),))
    report = run_benchmark(plan)
    result = report['summary'][1]
    assert len(calls) == result['attempts'] <= plan.max_attempts
    assert result['tokens'] is result['estimated_cost'] is None
    if cap == 1:
        assert calls == ['retry'] and result['failures'] == 2
    else:
        assert len(calls) == 4 and result['requests'] == 2 and result['model_updates'] == 2


def test_permanent_failure_does_not_repeat_or_break_other_models(calls):
    plan = Plan(rounds=2, models=(Model('rejected'), Model('pick')))
    report = run_benchmark(plan)
    assert calls == ['rejected', 'pick', 'pick']
    assert 'private.invalid' not in json.dumps(report)
    assert report['trials'][1]['status'] == 'rejected' and report['trials'][4]['status'] == 'skipped'
    assert report['summary'][1]['success_rate'] == 0 and report['summary'][1]['mae_delta'] is None
    assert report['summary'][2]['convergence_rounds'] is None


def test_cancel_during_stream_accounts_for_attempt_and_excludes_partial_rates(monkeypatch, calls):
    controller = SimulationController()
    monkeypatch.setattr(Provider, 'execute_request', lambda *args, **kwargs: controller.request_stop())
    report = run_benchmark(Plan(rounds=3, models=(Model('pick'),)), controller)
    assert report['cancelled'] and len(report['trials']) == 2
    assert report['trials'][-1]['status'] == 'cancelled'
    assert report['summary'][1]['attempts'] == 1 and report['summary'][1]['tokens'] is None
    assert all(not s['complete'] and s['success_rate'] is None for s in report['summary'])
    assert run_benchmark(Plan(), controller)['trials'] == []


def test_reversals_ignore_holds_and_unmeasured_updates():
    history = [dict(parameters=dict(a=a, b=b), source=source) for a, b, source in [
        (1, 2, 'model'), (2, 1, 'model'), (2, 1, 'local'), (1, 2, 'model'), (1+1e-12, 2, 'model')]]
    assert _changes(history) == dict(reversals=2, revisits=1, model_updates=1, local_updates=1)


def test_explicit_bounded_model_list_and_case_matrix():
    plan = Plan(TEMPLATE_IDS, repeats=3, attempt_limit=2, models=(Model('vendor/foo:bar-2'), Model('local')))
    assert len(plan.cases) == 36 and plan.max_attempts == 144
    assert len({r['seed'] for r in plan.cases}) == 3
    for opts in [dict(attempt_limit=0), dict(repeats=6), dict(laws=('bad',)), dict(models=(Model('A'), Model('A')))]:
        with pytest.raises(ValueError):
            Plan(**opts)
    for args in [('x', -1, 2), ('x', float('nan'), 2), ('x', 1), ('=formula',), ('https://host',), ('sk-not-a-key',)]:
        with pytest.raises(ValueError):
            Model(*args)
    CONFIG.update(LLM_PROVIDER='orcarouter', LLM_API_KEY='generic-key', ORCAROUTER_API_KEY='')
    with pytest.raises(ConnectionError):
        check_connection(plan)


def test_preflight_without_network_supports_keyless_local_servers_but_not_placeholder_cloud_keys(calls):
    plan = Plan(models=(Model('test'),))
    CONFIG.update(LLM_API_BASE_URL='https://api.openai.com/v1', LLM_API_KEY='your-api-key-here')
    with pytest.raises(ConnectionError):
        check_connection(plan)
    CONFIG.update(LLM_API_BASE_URL='http://127.0.0.1:8080/v1')
    assert check_connection(plan) == '127.0.0.1'
    assert not calls
