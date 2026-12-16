"""Desktop requires fresh wire gains, not defaults in the compatibility parser."""
from unittest.mock import Mock, patch

import pytest

from core.adapters import HardwareEnv
from core.config import CONFIG
from hw.bridge import SerialBridge


FRAME = "100,60,25,30,35"
PID = {"p": 1.0, "i": .1, "d": 0.0}


def bridge_with(lines):
    bridge = SerialBridge("DEMO", 115200, emit_console=False)
    bridge.connect = Mock(return_value=True)
    bridge.disconnect = Mock()
    bridge.read_line = Mock(side_effect=lines)
    bridge.send_profile_command = Mock(return_value=True)
    bridge.send_command = Mock(return_value=True)
    return bridge


@pytest.mark.parametrize("line,expected", [
    (FRAME + ",1,.1,0", "probe_pid"), (FRAME, "probe_partial"),
    (FRAME + ",1,.1", "probe_partial"), ("abc", "probe_bad_csv"), (None, "probe_quiet"),
])
def test_probe_is_passive_and_never_trusts_cached_gains(line, expected):
    pytest.importorskip("PySide6")
    from desktop.telemetry import check_telemetry
    bridge = bridge_with([line])
    bridge.parse_data(FRAME + ",1,.1,0")
    result = check_telemetry(bridge, lambda: bridge.read_line.called)
    assert result.status == expected
    bridge.disconnect.assert_called_once()
    bridge.send_command.assert_not_called()
    bridge.send_profile_command.assert_not_called()


def test_probe_always_disconnects():
    pytest.importorskip("PySide6")
    from desktop.telemetry import check_telemetry
    bridge = bridge_with([OSError("disconnected")])
    with pytest.raises(OSError):
        check_telemetry(bridge, lambda: False)
    bridge.connect.return_value = False
    assert check_telemetry(bridge, lambda: False).status == "probe_open_failed"
    assert bridge.disconnect.call_count == 2


def test_stale_frames_after_set_not_scored_and_rounded_readback_accepted():
    bridge = bridge_with([FRAME + ",1,.1,0", FRAME + ",2,.1,0", FRAME + ",2,.1,0"])
    env = HardwareEnv(bridge, PID, require_pid_readback=True)
    env.sample_callback = Mock()
    env.apply_pid({**PID, "p": 2.00049})
    with patch.dict(CONFIG, BUFFER_SIZE=2):
        assert [s["p"] for s in env.collect_samples()] == [2., 2.]
    assert not env.pending_readback
    assert env.sample_callback.call_count == 2
    bridge.send_profile_command.assert_called_once()


def test_wrong_readback_times_out_without_scoring_or_retrying_writes():
    bridge = bridge_with([FRAME + ",1,.1,0"])
    env = HardwareEnv(bridge, PID, require_pid_readback=True)
    env.apply_pid({**PID, "p": 2.})
    with patch("core.adapters.time.time", side_effect=[0, 0, 0, 0, 21, 21, 21]):
        assert env.collect_samples() == []
    assert "not confirmed" in env.last_collect_issue
    assert env.pending_readback
    bridge.send_profile_command.assert_called_once()


def test_cached_or_changing_gains_are_not_a_valid_round():
    bridge = bridge_with([FRAME, FRAME + ",1,.1,0", FRAME + ",2,.1,0", FRAME + ",1,.1,0"])
    env = HardwareEnv(bridge, PID, require_pid_readback=True)
    assert env.collect_samples() == []
    assert "Missing PID" in env.last_collect_issue
    assert env.collect_samples() == []
    assert "changed" in env.last_collect_issue
    bridge.parse_data(FRAME + ",1,.1,0,1,.1,0")
    env.apply_pid(PID, PID)
    assert env.collect_samples() == []
    assert "Missing PID" in env.last_collect_issue
