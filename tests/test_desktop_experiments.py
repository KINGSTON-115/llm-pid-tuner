"""Exercise the actual desktop archive format and standalone lab metrics together."""
from unittest.mock import patch

import pytest

from desktop.experiments import ImportProblem, examples, read_runs
from desktop.session import SessionArchive


def test_thermal_example_is_a_repeatable_p_vs_pi_experiment():
    a, b = examples("demo")
    assert a.target == b.target == 60
    assert a.initial == b.initial == 20
    assert a.duration == b.duration == 60
    assert a.parameters["i"] == 0 and b.parameters["i"] == .1
    assert a.metrics["tail_mae"] > 10 and b.metrics["tail_mae"] < .01
    assert a.metrics["settling_time_s"] is None
    assert b.metrics["settling_time_s"] == pytest.approx(19.4)


def test_archive_roundtrip_and_custom_parameters_do_not_mix(tmp_path):
    archive = SessionArchive()
    try:
        for row, gain in enumerate([1, 1, 2, 2, 2, 2]):
            archive.round = 1 if row < 4 else 2
            archive.sample(dict(timestamp=row * 500, setpoint=10, input=row, p=99,
                                parameters={"gain": gain, "bias": -1}))
        path = tmp_path / "桌面.csv"
        archive.export_csv(path)
        runs = read_runs(path)
        assert [r.round_number for r in runs] == ["1", "1", "2"]
        assert [r.parameters for r in runs] == [{"gain": g, "bias": -1} for g in (1, 2, 2)]
        assert all(r.duration == .5 and r.samples == 2 for r in runs)
        assert archive.count == 6 and not archive.handle.closed
    finally:
        archive.close()


@pytest.mark.parametrize("column,second", [("timestamp_ms", 1000), ("timestamp", 1000), ("time_s", 1)])
def test_nonuniform_measured_times_and_downward_step(tmp_path, column, second):
    path = tmp_path / "test.csv"
    path.write_text(f"{column},setpoint,input\n0,0,10\n{second},0,-1\n{4*second},0,0\n")
    run, = read_runs(path)
    assert run.duration == 4
    assert run.metrics["overshoot_percent"] == 10
    assert run.metrics["mae"] == pytest.approx((5.5 + 1.5) / 4)


def test_missing_metrics_and_separate_clock_resets(tmp_path):
    path = tmp_path / "segments.csv"
    path.write_text("time_s,setpoint,input\n2,0,0\n3,0,1\n1,0,2\n2,5,1\n")
    a, b, c = read_runs(path)
    assert a.metrics["overshoot_percent"] is None
    assert not b.metrics and not c.metrics
    assert b.trace == [(0, 2)]


@pytest.mark.parametrize("body,reason", [
    ("timestamp,time_s,setpoint,input\n1,1,1,1", "lab_format"),
    ("timestamp,setpoint,input\n0,2,1\n0,2,2", "lab_row"),
    ("timestamp,setpoint,input\n1,2,inf", "lab_row"),
    ("timestamp,setpoint,input,parameters\n0,2,3,invalid", "lab_row"),
    ("time_s,setpoint,input\n0,2,1e250", "lab_range"),
    ("time_s,setpoint,input\n0,2,0\n1,2,2\n2,2,3", "lab_limit"),
    ("time_s,setpoint,input\n0,2,0\n1,3,2", "lab_limit"),
])
def test_bad_rows_and_limits(tmp_path, body, reason):
    path = tmp_path / "bad.csv"
    path.write_text(body)
    with patch("desktop.experiments.MAX_SAMPLES", 2), patch("desktop.experiments.MAX_SEGMENTS", 1):
        with pytest.raises(ImportProblem, match=reason):
            read_runs(path)


def test_plot_buckets_preserve_peak_and_endpoints(tmp_path):
    path = tmp_path / "peak.csv"
    path.write_text("time_s,setpoint,input\n" + "".join(
        f"{i},10,{25 if i == 1234 else 0}\n" for i in range(8000)))
    run, = read_runs(path)
    assert len(run.trace) < 2000
    assert run.trace[0] == (0, 0) and run.trace[-1] == (7999, 0)
    assert (1234, 25) in run.trace and run.metrics["overshoot_percent"] == 150
