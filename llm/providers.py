import json
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional

from llm.usage import normalize_usage

class BaseLLMProvider(ABC):
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float):
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self.last_usage: Dict[str, Any] = {}
        self.include_stream_usage = True
        self.include_temperature = True
        self.usage_final = False

    @abstractmethod
    def execute_request(
        self,
        openai_msgs: List[Dict[str, Any]],
        anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str,
        on_chunk: Callable[[str], None],
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        pass

class OpenAISDKProvider(BaseLLMProvider):
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float):
        super().__init__(api_key, base_url, model, timeout)
        import openai
        self.client = openai.OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)

    def execute_request(
        self,
        openai_msgs: List[Dict[str, Any]],
        anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str,
        on_chunk: Callable[[str], None],
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.last_usage = {}
        self.usage_final = False
        options = {"stream_options": {"include_usage": True}} if self.include_stream_usage else {}
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=openai_msgs,
            **({"temperature": 0.3} if self.include_temperature else {}),
            stream=True,
            **options,
        )
        accumulated = ""
        try:
            for chunk in resp:
                raw_usage = getattr(chunk, "usage", None)
                if raw_usage is not None:
                    self.last_usage = normalize_usage(raw_usage)
                    self.usage_final = True
                if abort_check and abort_check():
                    break
                content_chunk = self._extract_chunk(chunk, accumulated)
                if content_chunk:
                    accumulated += content_chunk
                    on_chunk(content_chunk)
        finally:
            close = getattr(resp, "close", None)
            if close is not None:
                close()

    def _extract_chunk(self, chunk: Any, accumulated: str) -> str:
        choices = getattr(chunk, "choices", None) or []
        if not choices: return ""
        choice = choices[0]
        delta = getattr(choice, "delta", None)
        if delta is not None:
            delta_content = getattr(delta, "content", None)
            if isinstance(delta_content, str) and delta_content:
                return delta_content
        message = getattr(choice, "message", None)
        if message is None: return ""
        message_content = getattr(message, "content", None)
        if not isinstance(message_content, str) or not message_content:
            return ""
        if not accumulated: return message_content
        if message_content.startswith(accumulated):
            return message_content[len(accumulated):]
        return ""

class AnthropicSDKProvider(BaseLLMProvider):
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float):
        super().__init__(api_key, base_url, model, timeout)
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)

    def execute_request(
        self,
        openai_msgs: List[Dict[str, Any]],
        anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str,
        on_chunk: Callable[[str], None],
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.last_usage = {}
        self.usage_final = False
        with self.client.messages.stream(
            model=self.model,
            system=system_prompt,
            messages=anthropic_msgs,
            max_tokens=1000,
            # anthropic>=1.0 no longer takes temperature as a keyword argument,
            # but the API still reads it from the request body.
            extra_body={"temperature": 0.3} if self.include_temperature else {},
        ) as stream:
            for text in stream.text_stream:
                if text:
                    on_chunk(text)
                    if abort_check and abort_check():
                        break
            if not (abort_check and abort_check()):
                self.last_usage = normalize_usage(stream.get_final_message().usage, anthropic=True)
                self.usage_final = True

class HTTPFallbackProvider(BaseLLMProvider):
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float, is_anthropic: bool, requests_module=None):
        super().__init__(api_key, base_url, model, timeout)
        self.is_anthropic = is_anthropic
        if requests_module is None:
            import requests
            from requests.adapters import HTTPAdapter
            from urllib3.util.ssl_ import create_urllib3_context

            class SSLAdapter(HTTPAdapter):
                def init_poolmanager(self, *args, **kwargs):
                    context = create_urllib3_context()
                    context.load_default_certs()
                    context.options |= 0x4  # OP_LEGACY_SERVER_CONNECT
                    kwargs['ssl_context'] = context
                    return super().init_poolmanager(*args, **kwargs)

            self.requests = requests
            self.session = requests.Session()
            self.session.mount('https://', SSLAdapter())
        else:
            self.requests = requests_module
            self.session = requests_module.Session() if hasattr(requests_module, 'Session') else None

    def execute_request(
        self,
        openai_msgs: List[Dict[str, Any]],
        anthropic_msgs: List[Dict[str, Any]],
        system_prompt: str,
        on_chunk: Callable[[str], None],
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.last_usage = {}
        self.usage_final = False
        if self.is_anthropic:
            self._request_anthropic(anthropic_msgs, system_prompt, on_chunk, abort_check)
        else:
            self._request_openai(openai_msgs, on_chunk, abort_check)

    def _request_anthropic(self, msgs, system_prompt, on_chunk, abort_check):
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "system": system_prompt,
            "messages": msgs,
            **({"temperature": 0.3} if self.include_temperature else {}),
            "max_tokens": 1000,
            "stream": True,
        }
        base_url = self.base_url.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        session = self.session if self.session else self.requests
        with session.post(f"{base_url}/messages", headers=headers, json=payload, timeout=self.timeout, stream=True) as resp:
            resp.raise_for_status()
            self._parse_stream(resp, on_chunk, abort_check, self._extract_anthropic)

    def _extract_anthropic(self, data: Dict[str, Any]) -> str:
        if data.get("type") == "content_block_delta" and "delta" in data:
            return data["delta"].get("text", "")
        return ""

    def _request_openai(self, msgs, on_chunk, abort_check):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": msgs,
            **({"temperature": 0.3} if self.include_temperature else {}),
            "stream": True,
        }
        if self.include_stream_usage:
            payload["stream_options"] = {"include_usage": True}
        session = self.session if self.session else self.requests
        with session.post(f"{self.base_url}/chat/completions", headers=headers, json=payload, timeout=self.timeout, stream=True) as resp:
            resp.raise_for_status()
            self._parse_stream(resp, on_chunk, abort_check, self._extract_openai)

    def _extract_openai(self, data: Dict[str, Any]) -> str:
        choices = data.get("choices", [])
        if choices:
            message = choices[0].get("delta") or choices[0].get("message") or {}
            return message.get("content", "")
        return ""

    def _parse_stream(self, resp, on_chunk, abort_check, extract_fn):
        anthropic_usage = {}
        for line in resp.iter_lines():
            if abort_check and abort_check():
                break
            if not line: continue
            line_str = line.decode("utf-8")
            if line_str.startswith("data:"):
                data_str = line_str[5:].lstrip()
            elif line_str.startswith("{"):
                data_str = line_str  # Some compatible relays return a single JSON response.
            else:
                continue
            if data_str == "[DONE]": break
            try:
                data = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            if self.is_anthropic:
                raw_usage = data.get("message", {}).get("usage") if data.get("type") == "message_start" else data.get("usage")
                if isinstance(raw_usage, dict):
                    # Message delta output counts are cumulative, not increments.
                    anthropic_usage.update({k: v for k, v in raw_usage.items() if v is not None})
                    normalized = normalize_usage(anthropic_usage, anthropic=True)
                    self.last_usage.update({k: v for k, v in normalized.items() if v is not None})
                if data.get("type") == "message_stop":
                    self.usage_final = True
            elif isinstance(data.get("usage"), dict):
                self.last_usage = normalize_usage(data["usage"])
                self.usage_final = True
            chunk = extract_fn(data)
            if chunk:
                on_chunk(chunk)
                if abort_check and abort_check():
                    break
