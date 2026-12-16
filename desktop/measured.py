"""Measured-only desktop policy. No surrogate or synthetic gains on external systems."""
from core.controller_formula import finite
from pid_safety import apply_pid_guardrails


class MeasuredAdvisor:
    def __init__(self, tuner):
        self.tuner = tuner
        self.misses = 0
        self.suspended = False

    def get_usage_summary(self, start_attempt=0):
        return self.tuner.get_usage_summary(start_attempt=start_attempt)

    def analyze(self, data, history, *, tuning_mode, prompt_context):
        context = {**prompt_context, 'measured_contract': True}
        result = self.tuner.analyze(data, history, tuning_mode=tuning_mode, prompt_context=context)
        if isinstance(result, dict):
            action = str(result.get('tuning_action', '')).upper()
            if action == 'OBSERVE':
                self.misses = 0
                return dict(tuning_action='OBSERVE', analysis_summary=result.get('analysis_summary', ''))
            try:
                if 'controller_formula' in context:
                    params = result.get('parameters')
                    specs = context['controller_formula']['parameters']
                    if action not in ('', 'ADJUST_PARAMETERS') or not isinstance(params, dict) or not params or not params.keys() <= specs.keys():
                        raise ValueError
                    values = {k: finite(v) for k, v in params.items()}
                    if not any(not specs[k].get('locked') and v != context['current_parameters'][k] for k,v in values.items()):
                        raise ValueError
                else:
                    if action not in ('', 'ADJUST_PID'):
                        raise ValueError
                    dual = context.get('controller_count') == 2 or len(context['measured_gains']) == 2
                    if dual:
                        groups = [result.get('controller_1'), result.get('controller_2')]
                    else:
                        if 'controller_2' in result:
                            raise ValueError
                        groups = [result.get('controller_1', result)]
                    proposed = []
                    for current, patch in zip(context['measured_gains'], groups):
                        if not isinstance(patch, dict) or not current or not set('pid') <= patch.keys():
                            raise ValueError
                        if any(finite(patch[k]) < 0 for k in 'pid'):
                            raise ValueError
                        proposed.append(apply_pid_guardrails(current, patch, context['pid_limits'])[0])
                    if len(proposed) != len(groups) or proposed == context['measured_gains'] or proposed in context['rejected_gains']:
                        raise ValueError
                self.misses = 0
                return result
            except (KeyError, TypeError, ValueError):
                pass
        self.misses += 1
        self.suspended = self.misses >= 2 or self.tuner.permanent_failure is True
        return dict(tuning_action='OBSERVE', fallback_used=True,
                    analysis_summary='Unusable model reply; hold measured values without writing.')
