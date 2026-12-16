"""Short, passive telemetry check. Never construct a tuner or send device commands."""
from __future__ import annotations

from dataclasses import dataclass
from time import monotonic

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QVBoxLayout

from desktop.i18n import t
from desktop.widgets import card, label
from hw.bridge import DEMO_SERIAL_PORT_ALIASES, SerialBridge
from hw.profiles import DEFAULT_HARDWARE_PROFILE, normalize_hardware_profile


@dataclass
class ProbeResult:
    status: str = "probe_open_failed"
    received: int = 0
    valid: int = 0
    reported: int = 0
    latest: dict | None = None


def check_telemetry(bridge, cancelled, timeout=4.0):
    result = ProbeResult()
    generic = normalize_hardware_profile(bridge.hardware_profile) == DEFAULT_HARDWARE_PROFILE
    try:
        if cancelled() or not bridge.connect():
            return result
        deadline = monotonic() + timeout
        while not cancelled() and monotonic() < deadline and result.valid < 12:
            line = bridge.read_line()
            if not line:
                continue
            result.received += 1
            data = bridge.parse_data(line)
            if not data or (generic and data.get("sample_kind") != "csv"):
                continue
            result.valid += 1
            result.latest = data
            if data.get("pid_reported"):
                result.reported += 1
        if not result.received:
            result.status = "probe_quiet"
        elif not result.valid:
            result.status = "probe_bad_csv" if generic else "probe_bad_format"
        elif not generic:
            result.status = "probe_data"
        elif result.valid != result.reported:
            result.status = "probe_partial"
        else:
            result.status = "probe_pid"
        return result
    finally:
        bridge.disconnect()


class ProbeWorker(QThread):
    def __init__(self, parent, port, baud, profile):
        super().__init__(parent)
        self.port, self.baud, self.profile = port, baud, profile

    def run(self):
        try:
            bridge = SerialBridge(self.port, self.baud, emit_console=False)
            bridge.hardware_profile = self.profile
            self.result = check_telemetry(bridge, self.isInterruptionRequested)
        except Exception:
            self.result = ProbeResult("probe_failed")


class TelemetryDialog(QDialog):
    def __init__(self, parent, port, baud, profile):
        super().__init__(parent)
        self.setWindowTitle(t("probe"))
        self.setMinimumWidth(490)
        self._closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        layout.addWidget(label(t("probe"), "section"))
        device = t("probe_demo") if port.upper() in DEMO_SERIAL_PORT_ALIASES else port
        layout.addWidget(label(f"{device}  ·  {baud}  ·  {profile}", "muted", True))
        frame, content = card()
        self.status = label(t("probe_listening"), "section", True)
        self.counts = label("", "muted", True)
        self.details = label("", "", True)
        for widget in (self.status, self.counts, self.details):
            content.addWidget(widget)
        layout.addWidget(frame)
        layout.addWidget(label(t("probe_note"), "muted", True))
        actions = QHBoxLayout()
        actions.addStretch()
        self.close_button = QPushButton(t("cancel"))
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self.worker = ProbeWorker(self, port, baud, profile)
        self.worker.finished.connect(self._finish)
        self.worker.start()

    def reject(self):
        if self.worker.isRunning():
            self._closing = True
            self.worker.requestInterruption()
            self.close_button.setEnabled(False)
            return
        super().reject()

    def _finish(self):
        if self._closing:
            super().reject()
            return
        result = self.worker.result
        self.status.setText(t(result.status))
        self.counts.setText(t("probe_counts", valid=result.valid, total=result.received))
        if result.latest:
            data = result.latest
            text = t("probe_values", sp=data["setpoint"], pv=data["input"])
            if result.status == "probe_pid":
                text += "\n" + "    ".join(f"K{k} {data[k]:.5g}" for k in "pid")
            self.details.setText(text)
        self.close_button.setText(t("ok"))
