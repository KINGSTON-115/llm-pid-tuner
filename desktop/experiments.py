"""Offline measurements shared with the standalone, dependency-free PID lab."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from importlib import import_module
import math
from pathlib import Path
import re

# The distributable skill directory has a hyphen, so a normal import is not legal.
lab = import_module("skills.pid-tuning.scripts.pid_lab")
MAX_SAMPLES = 100_000
MAX_SEGMENTS = 2_000
MAX_BYTES = 32 * 1024 * 1024


class ImportProblem(ValueError):
    def __init__(self, key, **fields):
        super().__init__(key)
        self.key, self.fields = key, fields


@dataclass
class Run:
    source: str
    index: int
    round_number: str
    parameters: dict
    samples: int
    target: float
    initial: float
    metrics: dict
    trace: list[tuple[float, float]]

    @property
    def duration(self):
        return self.trace[-1][0]


def _trace(samples):
    """Keep endpoints and time-ordered extrema; metrics always use every point."""
    start = samples[0]["time_s"]
    stride = max(1, len(samples) // 800)
    points = [samples[0]]
    for offset in range(1, len(samples) - 1, stride):
        group = samples[offset:min(offset + stride, len(samples) - 1)]
        low = min(group, key=lambda s: s["input"])
        high = max(group, key=lambda s: s["input"])
        points.extend(sorted([low, high], key=lambda s: s["time_s"]) if low is not high else [low])
    if len(samples) > 1:
        points.append(samples[-1])
    return [(row["time_s"] - start, row["input"]) for row in points]


def _run(source, index, context, samples):
    values = lab.metrics(samples) or {}
    if any(not math.isfinite(v) or abs(v) > 1e100 for v in values.values() if isinstance(v, float)):
        raise ImportProblem("lab_range")
    if any(abs(s[k]) > 1e100 for s in samples for k in ("input", "setpoint")):
        raise ImportProblem("lab_range")
    parameters = context.get("formula_parameters") or context["parameters"]
    return Run(source, index, context["round"], {k: v for k, v in parameters.items() if v is not None},
               len(samples), samples[0]["setpoint"], samples[0]["input"], values, _trace(samples))


def read_runs(path, source=None):
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ImportProblem("lab_limit")
        segments = lab.read_segments(path, max_samples=MAX_SAMPLES, max_segments=MAX_SEGMENTS)
        return [_run(source or path.name, n, segment["context"], segment["samples"])
                for n, segment in enumerate(segments, 1)]
    except ImportProblem:
        raise
    except OSError as exc:
        raise ImportProblem("lab_file") from exc
    except (ArithmeticError, ValueError, csv.Error) as exc:
        if "limit exceeded" in str(exc):
            raise ImportProblem("lab_limit") from exc
        line = re.search(r"at line (\d+)", str(exc))
        if line:
            raise ImportProblem("lab_row", line=line[1]) from exc
        raise ImportProblem("lab_format") from exc


def examples(source, integral=.1):
    """Same first-order thermal plant and observation window; vary only Ki."""
    runs = []
    for index, ki in enumerate((0., integral), 1):
        rows = lab.simulate({
            "plant": {"ambient": 20., "gain": 2., "tau_s": 10.},
            "controller": {"kp": 1., "ki": ki, "kd": 0.},
            "experiment": {"initial_output": 20., "setpoint": 60., "dt_s": .2,
                           "duration_s": 60., "output_limits": [0., 100.]},
        })
        samples = [dict(row, time_s=row["timestamp_ms"] / 1000.) for row in rows]
        context = {"round": "", "parameters": {k: rows[0][k] for k in "pid"}}
        runs.append(_run(source, index, context, samples))
    return runs


def thermal_run(title, index, target, parameters, formula=None, seed=0):
    from desktop.preview import rollout
    points = rollout(target, parameters, formula, seed)
    samples = [dict(time_s=p["timestamp"]/1000, setpoint=target, input=p["input"], pwm=p["pwm"]) for p in points]
    return _run(title, index, {"parameters": parameters, "round": ""}, samples)
