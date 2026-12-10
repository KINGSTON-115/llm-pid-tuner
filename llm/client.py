#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm/client.py - LLM client wrapper with streaming and prompt selection.
"""

from __future__ import annotations

import time
import traceback
from typing import Any, Callable, Dict, List, Optional

from core.console import append_console_log
from llm import nodecode, orcarouter
from llm.prompts import SYSTEM_PROMPT, build_user_prompt, get_system_prompt
from llm.response_parser import parse_json_response
from llm.stream_formatter import JSONStreamFormatter
from llm.providers import BaseLLMProvider, OpenAISDKProvider, AnthropicSDKProvider, HTTPFallbackProvider
from llm.usage import rejects_stream_usage, usage_summary


class LLMTuner:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        provider: str = "openai",
        stream_callback: Optional[Callable[[str, bool], None]] = None,
        log_callback: Optional[Callable[[str, str], None]] = None,
        emit_console: bool = True,
        abort_check: Optional[Callable[[], bool]] = None,
        timeout: float = 60.0,
        debug_output: bool = False,
    ):
        self.api_key = api_key
        self.base_url = (base_url or "").rstrip("/")
        self.model = model
        self.provider_choice = self._normalize_provider_choice(provider)
        # OrcaRouter is a first-class provider: resolve its origins and
        # credential from the single credential seam before transport
        # selection, then reuse the unchanged OpenAI-compatible transport.
        self.orcarouter: Optional[orcarouter.OrcaRouterCredential] = None
        self.orcarouter_origins: Optional[orcarouter.OrcaRouterOrigins] = None
        self.is_nodecode: bool = False
        if orcarouter.is_orcarouter_provider(self.provider_choice):
            self._configure_orcarouter()
        elif nodecode.is_nodecode_provider(self.provider_choice):
            self._configure_nodecode()
        self.provider = self._resolve_transport()
        self.timeout = timeout
        self.debug_output = debug_output
        self.emit_console = emit_console
        self.stream_callback = stream_callback
        self.log_callback = log_callback
        self.abort_check = abort_check
        self.usage_attempts: List[Dict[str, Any]] = []
        self._request_index = 0

        self.llm_client: BaseLLMProvider = self._initialize_provider()
        # For backward compatibility in tests
        self.use_sdk = isinstance(self.llm_client, (OpenAISDKProvider, AnthropicSDKProvider))
        self.client = getattr(self.llm_client, "client", None)
        self.requests = getattr(self.llm_client, "requests", None)

    def _configure_orcarouter(self) -> None:
        """Point the provider at OrcaRouter's origins and credential.

        Both authentication choices (a pasted API key and the PKCE login)
        produce the same credential shape, so nothing below this line needs
        to know which one was used.
        """
        from core.config import CONFIG

        origins = orcarouter.resolve_origins(CONFIG)
        self.orcarouter_origins = origins
        record = orcarouter.resolve_credential(CONFIG, explicit_key=self.api_key)
        if not record.is_set:
            raise orcarouter.OrcaRouterError(
                "OrcaRouter is selected but no API key is configured. "
                "Paste one into ORCAROUTER_API_KEY, or run "
                "`python tuner.py --orcarouter-login` to authorize in a browser."
            )
        if record.state == orcarouter.REAUTH_NEEDED:
            raise orcarouter.OrcaRouterError(
                "The stored OrcaRouter key was rejected by the gateway. "
                "Run `python tuner.py --orcarouter-login` to issue a new one."
            )
        self.orcarouter = orcarouter.OrcaRouterCredential(
            api_key=record.api_key,
            source=record.source or "api_key",
            generation=record.generation,
            scope=record.scope or orcarouter.REQUESTED_SCOPE,
        )
        self.api_key = record.api_key
        # Inference always uses the API origin, never the auth origin.
        self.base_url = origins.api_base
        self.provider_choice = "openai"

    def _configure_nodecode(self) -> None:
        """Resolve Nodecode defaults and credentials onto OpenAI-compatible transport."""
        from core.config import CONFIG

        api_key = nodecode.effective_api_key(CONFIG, explicit_key=self.api_key)
        if not api_key:
            raise nodecode.NodecodeError(
                "Nodecode is selected but no API key is configured. "
                "Set NODECODE_API_KEY or LLM_API_KEY (keys start with sk-nc-)."
            )
        self.is_nodecode = True
        self.api_key = api_key
        self.base_url = nodecode.resolve_base_url(CONFIG, explicit_base_url=self.base_url)
        self.model = nodecode.resolve_model(CONFIG, explicit_model=self.model)
        self.provider_choice = "openai"

    def _initialize_provider(self) -> BaseLLMProvider:
        try:
            if self.provider == "openai":
                return OpenAISDKProvider(self.api_key, self.base_url, self.model, self.timeout)
            elif self.provider == "anthropic":
                return AnthropicSDKProvider(self.api_key, self.base_url, self.model, self.timeout)
        except ImportError:
            pass
        except Exception:
            if self.debug_output:
                traceback.print_exc()
                
        return HTTPFallbackProvider(
            self.api_key, 
            self.base_url, 
            self.model, 
            self.timeout, 
            is_anthropic=(self.provider == "anthropic")
        )

    @staticmethod
    def _normalize_provider_choice(provider: Optional[str]) -> str:
        normalized = str(provider or "").strip().lower()
        normalized = normalized.replace("-", "_").replace(" ", "_")
        return normalized or "openai"

    def _resolve_transport(self) -> str:
        if self.provider_choice in (
            "openai",
            "openai_compat",
            "openai_compatible",
            "openai_claude",
            "claude_openai",
            "claude_relay",
        ):
            return "openai"
        if self.provider_choice in ("anthropic", "anthropic_native", "claude_native"):
            return "anthropic"

        base_url_lower = self.base_url.lower()
        if self.provider_choice == "auto" and "api.anthropic.com" in base_url_lower:
            return "anthropic"
        return "openai"

    def _interruptible_sleep(self, seconds: float) -> bool:
        """Poll `abort_check` every 0.1s while sleeping."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.abort_check and self.abort_check():
                return False
            time.sleep(min(0.1, deadline - time.time()))
        return True

    def _emit_log(self, label: str, message: str) -> None:
        if self.log_callback is not None:
            self.log_callback(label, message)
        if self.emit_console:
            print(message)
            append_console_log(message)

    def _emit_stream_update(
        self,
        full_content: str,
        *,
        done: bool = False,
        formatter: Optional[JSONStreamFormatter] = None,
    ) -> None:
        if formatter is not None:
            formatter.process(full_content)
        if self.stream_callback is not None:
            self.stream_callback(full_content, done)

    def _call_with_retry(
        self, func: Callable[..., str], *args: Any, **kwargs: Any
    ) -> str:
        max_retries = 5
        delays = [2, 4, 8, 16, 32]
        last_exception: Optional[Exception] = None

        for attempt in range(max_retries):
            if self.abort_check and self.abort_check():
                return ""
            try:
                return func(*args, **kwargs)
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                response = getattr(exc, "response", None)
                if status is None and response is not None:
                    status = getattr(response, "status_code", None)
                if self.orcarouter is not None and status == 401:
                    from core.config import CONFIG, save_config

                    if orcarouter.OrcaRouterCredentialStore(CONFIG).mark_needs_reauth(
                        self.orcarouter.generation
                    ):
                        save_config()
                    raise orcarouter.OrcaRouterAuthError(
                        "OrcaRouter rejected the key (HTTP 401). Reconnect in settings or paste a new key.",
                        generation=self.orcarouter.generation,
                    ) from None
                if self.is_nodecode and status == 401:
                    raise nodecode.NodecodeAuthError(
                        "Nodecode rejected the API key (HTTP 401). Check NODECODE_API_KEY or LLM_API_KEY."
                    ) from None
                last_exception = exc
                if attempt < max_retries - 1:
                    self._emit_log(
                        "warn",
                        f"\n[WARN] LLM call failed: {exc}. Retrying in {delays[attempt]}s...",
                    )
                    if not self._interruptible_sleep(delays[attempt]):
                        return ""
                else:
                    self._emit_log(
                        "error",
                        f"\n[ERROR] LLM call failed after {max_retries} attempts: {exc}",
                    )
                    raise

        if last_exception is not None:
            raise last_exception
        return ""

    def get_usage_summary(self, start_attempt: int = 0) -> Dict[str, Any]:
        return usage_summary(self.usage_attempts[start_attempt:])

    def _invoke_provider(
        self, openai_msgs: List[Dict[str, Any]], anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str, on_chunk: Callable[[str], None],
    ) -> None:
        provider = self.llm_client
        provider.last_usage = {}
        provider.usage_final = False
        output_chars = 0
        started = time.monotonic()
        completed = False

        def measured_chunk(chunk: str) -> None:
            nonlocal output_chars
            output_chars += len(chunk)
            on_chunk(chunk)

        try:
            provider.execute_request(
                openai_msgs=openai_msgs, anthropic_msgs=anthropic_msgs,
                system_prompt=system_prompt, on_chunk=measured_chunk,
                abort_check=self.abort_check,
            )
            completed = not (self.abort_check and self.abort_check())
        finally:
            self.usage_attempts.append({
                "request": self._request_index, "transport": type(provider).__name__,
                "model": self.model, "completed": bool(completed),
                "input_chars": (
                    len(system_prompt) + sum(len(str(m.get("content", ""))) for m in anthropic_msgs)
                    if self.provider == "anthropic"
                    else sum(len(str(m.get("content", ""))) for m in openai_msgs)
                ),
                "output_chars": output_chars, "elapsed_sec": time.monotonic() - started,
                "usage": dict(provider.last_usage),
                "usage_final": provider.usage_final,
            })

    def _execute_request(
        self,
        openai_msgs: List[Dict[str, Any]],
        anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str = SYSTEM_PROMPT,
    ) -> str:
        self._emit_log("llm", "  LLM is thinking...")
        full_content = []
        formatter = JSONStreamFormatter() if self.emit_console else None

        def on_chunk(chunk: str) -> None:
            full_content.append(chunk)
            self._emit_stream_update("".join(full_content), formatter=formatter)

        def invoke() -> None:
            try:
                self._invoke_provider(openai_msgs, anthropic_msgs, system_prompt, on_chunk)
            except Exception as exc:
                if self.llm_client.include_stream_usage and not full_content and rejects_stream_usage(exc):
                    self.llm_client.include_stream_usage = False
                    self._emit_log("usage", "Provider rejected streaming usage; continuing without that option.")
                    self._invoke_provider(openai_msgs, anthropic_msgs, system_prompt, on_chunk)
                else:
                    raise

        try:
            invoke()
        except Exception as sdk_error:
            if (self.orcarouter is not None or self.is_nodecode) and getattr(sdk_error, "status_code", None) == 401:
                raise
            if self.use_sdk:
                self._emit_log(
                    "warn",
                    f"\n[WARN] SDK request failed, falling back to HTTP: {sdk_error}",
                )
                self.llm_client = HTTPFallbackProvider(
                    self.api_key,
                    self.base_url,
                    self.model,
                    self.timeout,
                    is_anthropic=(self.provider == "anthropic"),
                )
                self.use_sdk = False
                self.requests = self.llm_client.requests
                full_content.clear()
                invoke()
            else:
                raise

        final_text = "".join(full_content)
        if final_text:
            self._emit_stream_update(final_text, done=True)
        if self.emit_console:
            print()
            append_console_log(final_text + "\n")
        return final_text

    def request_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> Optional[Dict[str, Any]]:
        self._request_index += 1
        openai_msgs: List[Any] = [{"role": "system", "content": system_prompt}]
        anthropic_msgs: List[Any] = [{"role": "user", "content": user_prompt}]
        openai_msgs.append({"role": "user", "content": user_prompt})

        try:
            content = self._call_with_retry(
                self._execute_request, openai_msgs, anthropic_msgs, system_prompt
            )

            if self.debug_output:
                self._emit_log(
                    "debug", f"\n[LLM raw response preview]\n{content[:500]}...\n"
                )

            parsed = parse_json_response(content)
            if parsed:
                return parsed

            self._emit_log(
                "warn",
                "[WARN] LLM response could not be parsed as JSON; ignoring this round.",
            )
            return None
        except Exception as exc:
            self._emit_log("error", f"[ERROR] LLM request failed after retries: {exc}")
            return None

    def analyze(
        self,
        prompt_data: str,
        history_text: str,
        tuning_mode: str = "generic",
        prompt_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        system_prompt = get_system_prompt(tuning_mode, prompt_context=prompt_context)
        user_prompt = build_user_prompt(
            prompt_data,
            history_text,
            tuning_mode=tuning_mode,
            prompt_context=prompt_context,
        )
        return self.request_json(system_prompt=system_prompt, user_prompt=user_prompt)

