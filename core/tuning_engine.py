import math
import time
from typing import Any, Dict, Optional

from core.env import BaseTuningEnvironment, controller_requests_abort
from llm.client import LLMTuner
from llm.usage import usage_summary
from core.tuning_session import create_tuning_session, evaluate_completed_round, finalize_decision, record_rollback_round, apply_rollback, build_tuning_result, record_observation_round
from core.tuning_loop import publish_round_metrics, publish_decision, flatten_controller_result, publish_rollback
from core.config import CONFIG
from core.local_search import parameter_signature
from hw.profiles import DEFAULT_HARDWARE_PROFILE, normalize_hardware_profile
from sim.prompt_context import (
    build_hardware_prompt_context,
    build_simulink_prompt_context,
    _merge_prompt_context,
)
from sim.runtime import (
    EVENT_SAMPLE,
    QueueEventSink,
    emit_console_message as _console,
    emit_lifecycle as _emit_lifecycle,
    emit_log as _emit_log,
    publish_event,
)
from pid_safety import (
    adapt_simulink_pid_limits,
    apply_pid_guardrails,
    get_pid_limits,
    should_rollback_to_best,
    pid_equals,
    score_metrics,
)

def _stop_requested(controller: Any) -> bool:
    return controller is not None and getattr(controller, "should_stop", False)


def _tuner_usage(tuner: Any, start_attempt: int = 0) -> Dict[str, Any]:
    getter = getattr(tuner, "get_usage_summary", None)
    summary = getter(start_attempt=start_attempt) if callable(getter) else None
    if isinstance(summary, dict):
        return summary
    empty = usage_summary([])
    return {**empty, "tracking_available": False, "usage_complete": False,
            "reported_tokens": {k: None for k in empty["reported_tokens"]}}

def _mark_stopped_by_user(
    session: Any,
    event_sink: Optional[QueueEventSink],
    start_time: float,
    emit_console: bool,
) -> None:
    session.completed_reason = "stopped_by_user"
    _console(emit_console, "\n[INFO] Tuning stopped by user.")
    _emit_lifecycle(event_sink, start_time, "stopped", "Tuning stopped by user.")

def _emit_setpoint_feedback(
    env: BaseTuningEnvironment,
    event_sink: Optional[QueueEventSink],
    start_time: float,
    emit_console: bool,
) -> None:
    message = str(getattr(env, "last_setpoint_message", "") or "").strip()
    issue = str(getattr(env, "last_setpoint_issue", "") or "").strip()
    if message:
        _console(emit_console, f"[Setpoint] {message}")
        _emit_lifecycle(event_sink, start_time, "setpoint", message)
        env.last_setpoint_message = ""
    if issue:
        _console(emit_console, f"[WARN] {issue}")
        _emit_lifecycle(event_sink, start_time, "setpoint_warning", issue)
        env.last_setpoint_issue = ""

def _emit_sample_event(event_sink: Optional[QueueEventSink], data: Dict[str, float]) -> None:
    publish_event(
        event_sink,
        EVENT_SAMPLE,
        timestamp=float(data.get("timestamp", 0.0)),
        setpoint=float(data.get("setpoint", 0.0)),
        input=float(data.get("input", 0.0)),
        pwm=float(data.get("pwm", 0.0)),
        error=float(data.get("error", 0.0)),
        p=float(data.get("p", 0.0)),
        i=float(data.get("i", 0.0)),
        d=float(data.get("d", 0.0)),
        **(
            {
                "p2": float(data.get("p2", 0.0)),
                "i2": float(data.get("i2", 0.0)),
                "d2": float(data.get("d2", 0.0)),
            }
            if "p2" in data
            else {}
        ),
    )

def _pid_limits_for_prompt(pid_limits: Dict[str, Dict[str, float]]) -> Dict[str, Dict[str, float]]:
    global_ratio_limit = float(CONFIG.get("PID_MAX_INCREASE_RATIO", 0.0) or 0.0)
    prompt_limits: Dict[str, Dict[str, float]] = {}
    for key, value in pid_limits.items():
        item = dict(value)
        max_increase_ratio = max(1.0, float(item.get("max_increase_ratio", 1.0)))
        if global_ratio_limit > 1.0:
            max_increase_ratio = min(max_increase_ratio, global_ratio_limit)
        item["max_increase_ratio"] = max_increase_ratio
        prompt_limits[key] = item
    return prompt_limits

def _attach_pid_guardrail_context(
    prompt_context: Optional[Dict[str, Any]],
    pid_limits: Dict[str, Dict[str, float]],
) -> Dict[str, Any]:
    context = dict(prompt_context or {})
    context["pid_limits"] = _pid_limits_for_prompt(pid_limits)
    context["pid_limits_are_runtime_enforced"] = True
    return context

def run_tuning_engine(
    env: BaseTuningEnvironment,
    tuner: LLMTuner,
    llm_mode: str,
    event_sink: Optional[QueueEventSink] = None,
    controller: Any = None,
    emit_console: bool = True,
    disable_early_exit: bool = False,
    start_time: float = 0.0,
    current_stream_round: Optional[list] = None,
    max_rounds: Optional[int] = None,
) -> Dict[str, Any]:
    max_rounds = int(CONFIG["MAX_TUNING_ROUNDS"] if max_rounds is None else max_rounds)
    if max_rounds < 0:
        raise ValueError("max_rounds must be non-negative")
    if current_stream_round is None:
        current_stream_round = [0]
    if start_time == 0.0:
        start_time = time.time()

    if getattr(env, "controller_formula", None) is not None:
        from core.formula_tuning import run_formula_tuning
        return run_formula_tuning(env, tuner, llm_mode, event_sink, controller,
                                  max_rounds, disable_early_exit, start_time, current_stream_round)

    primary_pid, secondary_pid = env.get_current_pid()
    session = create_tuning_session(
        initial_pid=primary_pid,
        setpoint=env.get_setpoint(),
        require_avg_error_threshold=(llm_mode != "simulink"),
    )
    session.buffer.current_pid = dict(primary_pid)
    session.buffer.secondary_pid = dict(secondary_pid) if secondary_pid else None

    prompt_context = env.get_prompt_context()

    base_pid_limits = get_pid_limits(llm_mode)
    if llm_mode == "simulink":
        pid_limits = adapt_simulink_pid_limits(
            base_pid_limits,
            control_domain=str(prompt_context.get("control_domain", "") or ""),
            controller_1_sample_time=prompt_context.get("controller_1_sample_time", ""),
            controller_2_sample_time=prompt_context.get("controller_2_sample_time", ""),
            model_fixed_step=prompt_context.get("model_fixed_step", ""),
        )
    else:
        pid_limits = base_pid_limits

    prompt_context = _attach_pid_guardrail_context(prompt_context, pid_limits)
    usage_start = _tuner_usage(tuner)["transport_attempts"]
    observe_reference: Optional[Dict[str, Any]] = None
    local_streak, local_count = 0, 0
    local_rejected = set()
    rejected_gains = []
    measured_only = getattr(env, "measured_only", False) is True
    pending_local = None
    local_target = None

    while session.round_num < max_rounds:
        if controller_requests_abort(controller):
            _mark_stopped_by_user(session, event_sink, start_time, emit_console)
            break

        round_index = session.round_num + 1
        _console(emit_console, f"\n[Round {round_index}] Collecting data...")
        env.reset_buffer_state()
        _emit_lifecycle(event_sink, start_time, "collecting", f"Collecting data for round {round_index}.")

        session.buffer.reset()
        samples = env.collect_samples()
        _emit_setpoint_feedback(env, event_sink, start_time, emit_console)
        if controller_requests_abort(controller):
            _mark_stopped_by_user(session, event_sink, start_time, emit_console)
            break
        collect_warning = str(getattr(env, "last_collect_warning", "") or "").strip()
        if collect_warning:
            _console(emit_console, f"[WARN] {collect_warning}")
            _emit_lifecycle(event_sink, start_time, "warning", collect_warning)
        if not samples:
            if _stop_requested(controller):
                _mark_stopped_by_user(session, event_sink, start_time, emit_console)
                break

            collect_issue = str(getattr(env, "last_collect_issue", "") or "").strip()
            if collect_issue:
                session.completed_reason = "error"
                _console(emit_console, f"\n[ERROR] {collect_issue}")
                _emit_lifecycle(event_sink, start_time, "error", collect_issue)
                break

            _mark_stopped_by_user(session, event_sink, start_time, emit_console)
            break

        for data in samples:
            session.buffer.add(data)
            if getattr(env, "sample_callback", None) is None:
                _emit_sample_event(event_sink, data)

        _console(emit_console, f"[Round {round_index}] Collected {len(samples)} samples.")

        evaluation = evaluate_completed_round(session, dict(session.buffer.current_pid))
        if local_target is not None and evaluation.metrics["setpoint"] != local_target:
            local_rejected.clear()
            rejected_gains.clear()
            pending_local = None
            local_streak = 0
        local_target = evaluation.metrics["setpoint"]
        if pending_local and should_rollback_to_best(evaluation.metrics, pending_local):
            local_rejected.add(parameter_signature(evaluation.current_pid))
        pending_local = None
        observation_requested, observe_reference = observe_reference, None
        publish_round_metrics(event_sink, evaluation, round_index)

        if evaluation.best_result_updated and evaluation.best_result is not None:
            best_message = (
                f"Round {round_index} captured a new best PID: "
                f"P={evaluation.best_result['pid']['p']}, I={evaluation.best_result['pid']['i']}, D={evaluation.best_result['pid']['d']}"
            )
            _console(emit_console, f"[Best] Updated best -> P={evaluation.best_result['pid']['p']}, I={evaluation.best_result['pid']['i']}, D={evaluation.best_result['pid']['d']}")
            _emit_log(event_sink, start_time, "best", best_message)

        if evaluation.rollback_pid and not disable_early_exit:
            if measured_only:
                rejected_gains.append([dict(evaluation.current_pid)] + ([dict(session.buffer.secondary_pid)] if session.buffer.secondary_pid else []))
            rollback_message = record_rollback_round(
                session,
                evaluation,
                evaluation.rollback_pid,
                target_round=int(evaluation.best_result["round"]) if evaluation.best_result else None,
            )
            _console(emit_console, f"\n[WARN] {rollback_message}")
            _emit_lifecycle(event_sink, start_time, "rollback", rollback_message)

            apply_rollback(session, evaluation.rollback_pid, rollback_secondary_pid=evaluation.rollback_secondary_pid)
            publish_rollback(event_sink, round_index, evaluation, evaluation.rollback_pid, rollback_message)
            env.apply_pid(evaluation.rollback_pid, evaluation.rollback_secondary_pid)
            actual_primary, actual_secondary = env.get_current_pid()
            session.buffer.current_pid = dict(actual_primary)
            session.buffer.secondary_pid = (
                dict(actual_secondary) if actual_secondary is not None else None
            )
            rollback_apply_issue = str(getattr(env, "last_apply_issue", "") or "").strip()
            if rollback_apply_issue:
                session.completed_reason = "error"
                _console(emit_console, f"\n[ERROR] {rollback_apply_issue}")
                _emit_lifecycle(event_sink, start_time, "error", rollback_apply_issue)
                break
            _console(emit_console, "[CMD] Applied rollback PID.")
            continue

        if evaluation.completed_reason == "stable_rounds_reached" and not disable_early_exit:
            session.completed_reason = "stable_rounds_reached"
            _console(emit_console, f"\n[SUCCESS] Reached {evaluation.stable_rounds} stable rounds. Stopping early.")
            _emit_lifecycle(event_sink, start_time, "completed", f"Reached {evaluation.stable_rounds} stable rounds.")
            break

        if evaluation.good_enough and not disable_early_exit:
            record_observation_round(session, evaluation)
            message = (
                f"Round {round_index} met good-enough criteria "
                f"({evaluation.stable_rounds}/{CONFIG['REQUIRED_STABLE_ROUNDS']} stable rounds); "
                "holding PID and observing the next round."
            )
            _console(emit_console, f"[Observe] {message}")
            _emit_lifecycle(event_sink, start_time, "observing", message)
            continue

        if round_index == max_rounds:
            record_observation_round(session, evaluation, reason="Round budget exhausted; retain the last measured parameters.")
            break

        if (
            observation_requested is not None
            and not disable_early_exit
            and evaluation.metrics["status"] in {"STABLE", "SLOW_RESPONSE"}
            and math.isfinite(score_metrics(evaluation.metrics))
            and math.isfinite(score_metrics(observation_requested))
            and evaluation.metrics["overshoot"] <= session.good_enough_rules["overshoot_threshold"]
            and evaluation.metrics["setpoint"] == observation_requested.get("setpoint")
            and pid_equals(evaluation.current_pid, observation_requested["_pid"])
            and session.buffer.secondary_pid == observation_requested["_secondary_pid"]
            and not should_rollback_to_best(evaluation.metrics, observation_requested)
        ):
            message = "OBSERVE requested: held gains for one additional measured round without a model call."
            record_observation_round(session, evaluation, reason=message)
            _emit_lifecycle(event_sink, start_time, "observing", message)
            continue

        if (
            str(evaluation.metrics.get("status", "")).upper() == "STABLE"
            and evaluation.good_enough_detail
        ):
            message = (
                "Stable but still tuning because good-enough criteria were not met: "
                f"{evaluation.good_enough_detail}."
            )
            _console(emit_console, f"[Observe] {message}")
            _emit_lifecycle(event_sink, start_time, "observing_pending", message)

        if llm_mode == "generic" and hasattr(env, "bridge"):
            bridge = env.bridge
            # Determine secondary pid presence via buffer state
            sec_pid = session.buffer.secondary_pid
            hardware_context = build_hardware_prompt_context(
                getattr(bridge, "serial_port", "unknown"),
                sec_pid,
                hardware_profile=normalize_hardware_profile(
                    getattr(bridge, "hardware_profile", DEFAULT_HARDWARE_PROFILE)
                ),
            )
            prompt_context = _merge_prompt_context(prompt_context, hardware_context)
            prompt_context = _attach_pid_guardrail_context(prompt_context, pid_limits)

        if llm_mode == "simulink" and hasattr(env, "bridge"):
            bridge = env.bridge
            prompt_context = build_simulink_prompt_context(
                    model_path=getattr(bridge, "model_path", ""),
                    pid_block_path=getattr(bridge, "pid_block_path", ""),
                    output_signal=getattr(bridge, "output_signal", ""),
                    sim_step_time=getattr(bridge, "sim_step_time", 1.0),
                    control_signal=(
                        getattr(bridge, "resolved_control_signal", "")
                        or getattr(bridge, "control_signal", "")
                    ),
                    output_signal_candidates=getattr(bridge, "output_signal_candidates", []),
                    pwm_signal_available=getattr(bridge, "has_control_signal", False),
                )

            # Apply dynamic guardrail hint based on config
            global_ratio_limit = float(CONFIG.get("PID_MAX_INCREASE_RATIO", 0.0))
            if global_ratio_limit > 1.0:
                prompt_context["per_round_guardrail_hint"] = (
                    f"Simulation environment. Each round may raise P/I/D by up to {global_ratio_limit}x the current value. "
                    "You MUST strictly follow this limit."
                )

            prompt_context.update({
                "setpoint_block": getattr(bridge, "setpoint_block", ""),
                "resolved_output_signal": getattr(bridge, "resolved_output_signal", ""),
                "resolved_control_signal": getattr(bridge, "resolved_control_signal", ""),
                "output_signal_candidates": getattr(bridge, "output_signal_candidates", []),
                "controller_2_path": getattr(bridge, "secondary_pid_block_path", ""),
                "control_domain": getattr(bridge, "control_domain", ""),
                "model_solver_type": getattr(bridge, "model_solver_type", ""),
                "model_solver_name": getattr(bridge, "model_solver_name", ""),
                "model_fixed_step": getattr(bridge, "model_fixed_step", ""),
                "controller_1_sample_time": getattr(bridge, "controller_1_sample_time", ""),
                "controller_2_sample_time": getattr(bridge, "controller_2_sample_time", ""),
                "controller_count": 2 if getattr(bridge, "secondary_pid_block_path", "") else 1,
            })
            prompt_context = _attach_pid_guardrail_context(prompt_context, pid_limits)

        result = None
        local_enabled = getattr(env, "local_search_enabled", False)
        harness = getattr(env, "thermal_harness", None)
        if harness is not None:
            def requesting():
                current_stream_round[0] = round_index
                _emit_lifecycle(event_sink, start_time, "llm_request", f"Requesting PID for round {round_index}.")

            result = harness.decide(evaluation.current_pid, samples, evaluation.metrics, round_index,
                                    tuner, requesting, local_rejected)
            result.update(result.pop("parameters", {}))
            if result["source"] == "local":
                local_count += 1
                pending_local = dict(evaluation.metrics)
            if harness.calls > session.decision_requests:
                session.decision_requests = harness.calls
                usage = _tuner_usage(tuner, usage_start)
                publish_event(event_sink, "llm_usage", round=round_index,
                              usage={k: v for k, v in usage.items() if k != "attempts"})
        elif local_enabled and session.buffer.secondary_pid is None:
            from core.local_search import rank_candidates, pid_bounds, compact_predictions
            preview = getattr(env, "preview_parameters", None)
            if callable(preview):
                plan = rank_candidates(evaluation.current_pid, pid_bounds(evaluation.current_pid, pid_limits), preview,
                                       overshoot_limit=session.good_enough_rules["overshoot_threshold"],
                                       rejected=local_rejected,
                                       project=lambda candidate: apply_pid_guardrails(evaluation.current_pid, candidate, limits=pid_limits)[0])
                publish_event(event_sink, "local_search", round=evaluation.round_index, prediction=plan)
                prompt_context["local_predictions"] = compact_predictions(plan, evaluation.current_pid)
                selected = plan["selected"]
                if selected and (local_streak < 2 or getattr(env, "local_only", False)):
                    result = {**selected["parameters"], "tuning_action": "ADJUST_PID", "status": "TUNING",
                              "analysis_summary": "Local model predicts lower error; verify the candidate with measured response."}
                    local_streak += 1
                    local_count += 1
                    pending_local = dict(evaluation.metrics)
        if controller_requests_abort(controller):
            _mark_stopped_by_user(session, event_sink, start_time, emit_console)
            break
        if result is None:
            if measured_only:
                if tuner.suspended:
                    session.completed_reason = "error"
                    _emit_lifecycle(event_sink, start_time, "error", "Model unavailable or repeatedly ineffective. No further writes.")
                    break
                prompt_context["measured_gains"] = [dict(evaluation.current_pid)]
                if session.buffer.secondary_pid:
                    prompt_context["measured_gains"].append(dict(session.buffer.secondary_pid))
                prompt_context["rejected_gains"] = rejected_gains[-4:]
                prompt_context["overshoot_limit_percent"] = session.good_enough_rules["overshoot_threshold"]
            current_stream_round[0] = evaluation.round_index
            _emit_lifecycle(event_sink, start_time, "llm_request", f"Requesting PID for round {evaluation.round_index}.")
            session.decision_requests += 1
            result = tuner.analyze(
                session.buffer.to_prompt_data(),
                session.history.to_prompt_text(best_result=session.best_result),
                tuning_mode=llm_mode,
                prompt_context=prompt_context,
            )
            local_streak = 0
            usage = _tuner_usage(tuner, usage_start)
            publish_event(event_sink, "llm_usage", round=evaluation.round_index,
                          usage={k: v for k, v in usage.items() if k != "attempts"})

        if controller_requests_abort(controller):
            _mark_stopped_by_user(session, event_sink, start_time, emit_console)
            break

        if not result:
            _console(emit_console, "[WARN] LLM unavailable, using fallback.")
            _emit_lifecycle(event_sink, start_time, "fallback", f"LLM unavailable at round {evaluation.round_index}; using fallback.")

        secondary_result = None
        if result:
            result, _primary_result, secondary_result = flatten_controller_result(result, evaluation.current_pid)
        if result and str(result.get("tuning_action", "")).upper() == "OBSERVE":
            result = {**result, **evaluation.current_pid, "tuning_action": "OBSERVE"}
            secondary_result = None
            observe_reference = dict(evaluation.metrics)
            observe_reference["_pid"] = dict(evaluation.current_pid)
            observe_reference["_secondary_pid"] = (
                dict(session.buffer.secondary_pid) if session.buffer.secondary_pid is not None else None
            )
        # finalize_decision builds the guardrailed fallback suggestion itself
        # when ``result`` is still empty.
        decision = finalize_decision(session, evaluation, result, limits=pid_limits)
        if harness is not None and result.get("guardrail_notes"):
            decision.guardrail_notes.extend(result["guardrail_notes"])
            session.guardrail_count += 1
        details = {"source": result["source"], "changes": result.get("changes", {})} if harness is not None else {}
        publish_decision(event_sink, evaluation.round_index, decision, **details)

        _console(emit_console, f"\n[Action] {decision.action} -> P={decision.safe_pid['p']}, I={decision.safe_pid['i']}, D={decision.safe_pid['d']}")
        if decision.status == "DONE":
            _emit_log(event_sink, start_time, "verify", "LLM suggested DONE; measured convergence criteria still require verification.")

        if decision.action == "OBSERVE":
            # Avoid resetting device integrators by rewriting unchanged gains.
            continue

        safe_primary = decision.safe_pid
        safe_secondary = None
        if isinstance(secondary_result, dict):
            sec_curr = dict(session.buffer.secondary_pid) if session.buffer.secondary_pid is not None else {"p": 0.0, "i": 0.0, "d": 0.0}
            # Use the same limits as primary controller for secondary controller
            safe_secondary, sec_notes = apply_pid_guardrails(sec_curr, secondary_result, limits=pid_limits)
            if sec_notes:
                _console(emit_console, f"[Guardrail] Controller 2: {'; '.join(sec_notes)}")

        env.apply_pid(safe_primary, safe_secondary)
        actual_primary, actual_secondary = env.get_current_pid()
        session.buffer.current_pid = dict(actual_primary)
        session.buffer.secondary_pid = (
            dict(actual_secondary) if actual_secondary is not None else None
        )
        apply_issue = str(getattr(env, "last_apply_issue", "") or "").strip()
        if apply_issue:
            session.completed_reason = "error"
            _console(emit_console, f"\n[ERROR] {apply_issue}")
            _emit_lifecycle(event_sink, start_time, "error", apply_issue)
            break
        _console(emit_console, "[CMD] Applied new PID parameters.")

    if (
        session.round_num >= max_rounds
        and session.completed_reason == "max_rounds_reached"
    ):
        _console(emit_console, "\n[INFO] Reached maximum tuning rounds.")
        _emit_lifecycle(event_sink, start_time, "completed", "Reached maximum tuning rounds.")

    final_primary, final_secondary = env.get_current_pid()
    return {
        "elapsed_sec": time.time() - start_time,
        "llm_usage": _tuner_usage(tuner, usage_start),
        "local_decisions": local_count,
        **build_tuning_result(
            session,
            final_pid=dict(final_primary),
            final_secondary_pid=final_secondary,
            stopped=session.completed_reason == "stopped_by_user",
        )
    }
