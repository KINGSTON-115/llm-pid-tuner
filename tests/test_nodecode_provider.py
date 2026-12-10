"""Tests for the named Nodecode OpenAI-compatible provider integration."""

from __future__ import annotations

import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import benchmark
from core.config import CONFIG, DEFAULT_CONFIG
from core.doctoring import collect_doctor_checks, models_endpoint
from llm import nodecode
from llm.client import LLMTuner
from llm.providers import HTTPFallbackProvider


FAKE_KEY = "sk-nc-test-000000000000000000000000"


def _identity_tr(_zh: str, en: str) -> str:
    return en


@pytest.fixture
def local_openai_gateway():
    seen = []
    mode = {"status": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": body,
            })
            if mode["status"] == 401:
                err = json.dumps({"error": {"message": "Invalid API key", "type": "authentication_error"}}).encode()
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            content = json.dumps({
                "status": "TUNING",
                "tuning_action": "ADJUST",
                "p": 12.5,
                "i": 0.4,
                "d": 0.08,
                "analysis_summary": "Reduced overshoot slightly.",
                "thought_process": "Damping ratio improved.",
            })
            c1 = json.dumps({"choices": [{"delta": {"content": content}}]})
            c2 = json.dumps({
                "choices": [],
                "usage": {"prompt_tokens": 42, "completion_tokens": 24, "total_tokens": 66},
            })
            payload = f"data: {c1}\n\ndata: {c2}\n\ndata: [DONE]\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/v1", seen, mode
    server.shutdown()
    server.server_close()
    thread.join(2)


def test_provider_aliases_and_defaults():
    assert nodecode.is_nodecode_provider("nodecode")
    assert nodecode.is_nodecode_provider("Nodecode")
    assert nodecode.is_nodecode_provider("nodecode-ai")
    assert nodecode.is_nodecode_provider("nodecode_ai")
    assert not nodecode.is_nodecode_provider("openai")
    assert not nodecode.is_nodecode_provider("orcarouter")

    assert nodecode.resolve_base_url({}) == "https://api.nodecode.ai/v1"
    assert nodecode.resolve_base_url({"LLM_API_BASE_URL": "https://api.openai.com/v1"}) == "https://api.nodecode.ai/v1"
    assert nodecode.resolve_base_url({"LLM_API_BASE_URL": "https://api.nodecode.ai"}) == "https://api.nodecode.ai/v1"
    assert nodecode.resolve_base_url({"LLM_API_BASE_URL": "http://127.0.0.1:9999/v1"}) == "http://127.0.0.1:9999/v1"
    assert nodecode.resolve_base_url(
        {"NODECODE_API_BASE_URL": "https://proxy.example.com/v1", "LLM_API_BASE_URL": "http://127.0.0.1:9999/v1"}
    ) == "https://proxy.example.com/v1"

    assert nodecode.resolve_model({}) == "nodecode-cyber-v1"
    assert nodecode.resolve_model({"LLM_MODEL_NAME": "gpt-4o"}) == "nodecode-cyber-v1"
    assert nodecode.resolve_model({"LLM_MODEL_NAME": "nodecode-decide-v1"}) == "nodecode-decide-v1"


def test_api_key_precedence_and_missing_key_error():
    assert nodecode.effective_api_key({"NODECODE_API_KEY": FAKE_KEY, "LLM_API_KEY": "sk-old"}) == FAKE_KEY
    assert nodecode.effective_api_key({"NODECODE_API_KEY": "", "LLM_API_KEY": FAKE_KEY}) == FAKE_KEY
    assert nodecode.effective_api_key({"NODECODE_API_KEY": "", "LLM_API_KEY": "your-api-key-here"}) == ""

    with patch.dict(CONFIG, {**DEFAULT_CONFIG, "LLM_PROVIDER": "nodecode", "NODECODE_API_KEY": "", "LLM_API_KEY": "your-api-key-here"}, clear=True):
        with pytest.raises(nodecode.NodecodeError, match="NODECODE_API_KEY"):
            LLMTuner("your-api-key-here", "https://api.openai.com/v1", "gpt-4o", "nodecode", emit_console=False)


def test_llmtuner_resolves_nodecode_defaults_and_streams_over_real_openai_sdk(local_openai_gateway):
    pytest.importorskip("openai")
    base_url, seen, _mode = local_openai_gateway

    with patch.dict(
        CONFIG,
        {
            **DEFAULT_CONFIG,
            "LLM_PROVIDER": "nodecode",
            "LLM_API_KEY": "sk-stale-openai-key",
            "LLM_API_BASE_URL": "https://api.openai.com/v1",
            "LLM_MODEL_NAME": "gpt-4o",
            "NODECODE_API_KEY": FAKE_KEY,
            "NODECODE_API_BASE_URL": base_url,
        },
        clear=True,
    ):
        tuner = LLMTuner(
            CONFIG["LLM_API_KEY"],
            CONFIG["LLM_API_BASE_URL"],
            CONFIG["LLM_MODEL_NAME"],
            CONFIG["LLM_PROVIDER"],
            emit_console=False,
            timeout=10.0,
        )
        assert tuner.is_nodecode is True
        assert tuner.provider == "openai"
        assert tuner.api_key == FAKE_KEY
        assert tuner.base_url == base_url
        assert tuner.model == "nodecode-cyber-v1"

        result = tuner.request_json(system_prompt="Return JSON.", user_prompt="Tune PID.")

    assert result is not None
    assert result["p"] == 12.5
    assert result["status"] == "TUNING"
    assert len(seen) == 1
    assert seen[0]["path"] == "/v1/chat/completions"
    assert seen[0]["auth"] == f"Bearer {FAKE_KEY}"
    assert seen[0]["body"]["model"] == "nodecode-cyber-v1"
    assert seen[0]["body"]["stream"] is True
    assert seen[0]["body"]["temperature"] == 0.3
    assert seen[0]["body"]["stream_options"] == {"include_usage": True}
    summary = tuner.get_usage_summary()
    assert summary["usage_complete"] is True
    assert summary["reported_tokens"]["input_tokens"] == 42
    assert summary["reported_tokens"]["output_tokens"] == 24


def test_llmtuner_http_fallback_streams_nodecode(local_openai_gateway):
    base_url, seen, _mode = local_openai_gateway

    with patch.dict(
        CONFIG,
        {
            **DEFAULT_CONFIG,
            "LLM_PROVIDER": "nodecode",
            "NODECODE_API_KEY": FAKE_KEY,
            "NODECODE_API_BASE_URL": base_url,
        },
        clear=True,
    ):
        tuner = LLMTuner(
            "your-api-key-here",
            "https://api.openai.com/v1",
            "gpt-4o",
            "nodecode",
            emit_console=False,
            timeout=10.0,
        )
        tuner.llm_client = HTTPFallbackProvider(tuner.api_key, tuner.base_url, tuner.model, tuner.timeout, False)
        tuner.use_sdk = False
        result = tuner.request_json(system_prompt="Return JSON.", user_prompt="Tune PID.")

    assert result is not None
    assert result["i"] == 0.4
    assert len(seen) == 1
    assert seen[0]["auth"] == f"Bearer {FAKE_KEY}"
    assert seen[0]["body"]["model"] == "nodecode-cyber-v1"


def test_llmtuner_nodecode_fails_fast_on_401(local_openai_gateway):
    pytest.importorskip("openai")
    base_url, seen, mode = local_openai_gateway
    mode["status"] = 401

    with patch.dict(
        CONFIG,
        {
            **DEFAULT_CONFIG,
            "LLM_PROVIDER": "nodecode",
            "NODECODE_API_KEY": "sk-nc-invalid",
            "NODECODE_API_BASE_URL": base_url,
        },
        clear=True,
    ):
        logs = []
        tuner = LLMTuner(
            "your-api-key-here",
            "https://api.openai.com/v1",
            "gpt-4o",
            "nodecode",
            log_callback=lambda label, msg: logs.append((label, msg)),
            emit_console=False,
            timeout=10.0,
        )
        # Direct retry seam raises terminal NodecodeAuthError on attempt 1.
        with pytest.raises(nodecode.NodecodeAuthError, match="HTTP 401"):
            tuner._call_with_retry(
                tuner._execute_request,
                [{"role": "user", "content": "Tune PID."}],
                [{"role": "user", "content": "Tune PID."}],
                "Return JSON.",
            )
        assert len(seen) == 1

        # High-level request_json logs the auth error and returns None without retries.
        result = tuner.request_json(system_prompt="Return JSON.", user_prompt="Tune PID.")
        assert result is None
        assert any("HTTP 401" in msg for _label, msg in logs)

    # Exactly 1 request per call: no 5x retry sleep and no HTTP fallback.
    assert len(seen) == 2


def test_doctoring_supports_nodecode_dedicated_key_and_default_endpoint():
    url, headers = models_endpoint("nodecode", "", FAKE_KEY)
    assert url == "https://api.nodecode.ai/v1/models"
    assert headers == {"Authorization": f"Bearer {FAKE_KEY}"}

    seen_urls = []

    def fake_get(endpoint, headers=None, timeout=5):
        seen_urls.append((endpoint, headers))
        return types.SimpleNamespace(status_code=200, ok=True)

    cfg = {
        **DEFAULT_CONFIG,
        "LLM_PROVIDER": "nodecode",
        "LLM_API_KEY": "your-api-key-here",
        "LLM_API_BASE_URL": "",
        "LLM_MODEL_NAME": "",
        "NODECODE_API_KEY": FAKE_KEY,
    }
    checks = collect_doctor_checks(
        cfg,
        config_path="config.json",
        tr_fn=_identity_tr,
        initialize_runtime_config_fn=lambda **_kw: None,
        requests_get=fake_get,
        list_serial_ports=lambda: [],
        path_exists=lambda _p: True,
        getenv=lambda _k: None,
    )
    by_name = {c.name: c for c in checks}
    assert by_name["config fields"].status == "PASS"
    assert "nodecode-cyber-v1" in by_name["config fields"].detail
    assert by_name["API reachability"].status == "PASS"
    assert seen_urls == [("https://api.nodecode.ai/v1/models", {"Authorization": f"Bearer {FAKE_KEY}"})]

    # Missing key must fail config fields check
    cfg_missing = {**cfg, "NODECODE_API_KEY": ""}
    checks_missing = collect_doctor_checks(
        cfg_missing,
        config_path="config.json",
        tr_fn=_identity_tr,
        initialize_runtime_config_fn=lambda **_kw: None,
        requests_get=fake_get,
        list_serial_ports=lambda: [],
        path_exists=lambda _p: True,
        getenv=lambda _k: None,
    )
    assert {c.name: c for c in checks_missing}["config fields"].status == "FAIL"


def test_benchmark_create_llm_tuner_accepts_nodecode_api_key():
    with patch.dict(
        CONFIG,
        {
            **DEFAULT_CONFIG,
            "LLM_PROVIDER": "nodecode",
            "LLM_API_KEY": "your-api-key-here",
            "NODECODE_API_KEY": FAKE_KEY,
        },
        clear=True,
    ):
        tuner = benchmark.create_llm_tuner()
        assert tuner.is_nodecode is True
        assert tuner.api_key == FAKE_KEY
        assert tuner.base_url == "https://api.nodecode.ai/v1"
        assert tuner.model == "nodecode-cyber-v1"


def test_desktop_settings_and_session_support_nodecode_and_redact_key(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication, QDialog
    from desktop.app import Workbench
    from desktop.session import DesktopSession, RunOptions
    from desktop.settings import SettingsDialog

    app = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"custom_keep": True}), encoding="utf-8")

    with patch.dict(CONFIG, {**DEFAULT_CONFIG}, clear=True):
        with patch("core.config.CONFIG_PATH", str(cfg_path)):
            dialog = SettingsDialog()
            try:
                idx = dialog.fields["LLM_PROVIDER"].findData("nodecode")
                assert idx >= 0
                dialog.fields["LLM_PROVIDER"].setCurrentIndex(idx)
                assert dialog.fields["LLM_API_BASE_URL"].isEnabled()
                assert dialog.fields["LLM_MODEL_NAME"].isEnabled()
                assert dialog.fields["LLM_API_KEY"].isEnabled()
                assert dialog.fields["LLM_API_BASE_URL"].text() == "https://api.nodecode.ai/v1"
                assert dialog.fields["LLM_MODEL_NAME"].text() == "nodecode-cyber-v1"
                dialog.fields["LLM_API_KEY"].setText(FAKE_KEY)
                dialog._save()
                assert dialog.result() == QDialog.DialogCode.Accepted
            finally:
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["LLM_PROVIDER"] == "nodecode"
    assert saved["LLM_API_BASE_URL"] == "https://api.nodecode.ai/v1"
    assert saved["LLM_MODEL_NAME"] == "nodecode-cyber-v1"
    assert saved["LLM_API_KEY"] == FAKE_KEY
    assert saved["custom_keep"] is True

    # RunOptions validates Nodecode even with blank URL/model, rejects non-HTTP URL
    with patch.dict(
        CONFIG,
        {**DEFAULT_CONFIG, "LLM_PROVIDER": "nodecode", "LLM_API_BASE_URL": "", "LLM_MODEL_NAME": "", "NODECODE_API_KEY": FAKE_KEY},
        clear=True,
    ):
        RunOptions(strategy="ai", samples=50, rounds=1, speed=50).validate()

        # Secret redaction in DesktopSession error events
        session = DesktopSession(RunOptions(strategy="ai", samples=50, rounds=1, speed=50))
        with patch("desktop.session.LLMTuner", side_effect=RuntimeError(f"failed with {FAKE_KEY}")):
            session.start()
            session.thread.join(3)
        events = []
        while not session.events.empty():
            events.append(session.events.get_nowait())
        err_msgs = [e.get("message", "") for e in events if e.get("phase") == "error"]
        assert any("••••" in m and FAKE_KEY not in m for m in err_msgs)

        # Secret redaction and resolved model hint in Workbench
        win = Workbench()
        try:
            assert FAKE_KEY not in win._safe_text(f"token={FAKE_KEY}")
            assert "••••" in win._safe_text(f"token={FAKE_KEY}")
            win.strategy.setCurrentIndex(win.strategy.findData("ai"))
            assert "nodecode-cyber-v1" in win.mode_hint.text()
        finally:
            win.close()
            win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    with patch.dict(
        CONFIG,
        {**DEFAULT_CONFIG, "LLM_PROVIDER": "nodecode", "LLM_API_BASE_URL": "ftp://bad.example", "LLM_MODEL_NAME": ""},
        clear=True,
    ):
        with pytest.raises(ValueError):
            RunOptions(strategy="ai", samples=50, rounds=1, speed=50).validate()
    _ = app
