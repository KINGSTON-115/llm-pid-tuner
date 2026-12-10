#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nodecode provider defaults and credential resolution helpers."""

from __future__ import annotations

from typing import Any, Mapping, Optional
from urllib.parse import urlparse


PROVIDER_NAME = "nodecode"
DEFAULT_API_BASE = "https://api.nodecode.ai/v1"
DEFAULT_MODEL = "nodecode-cyber-v1"
DOCS_URL = "https://nodecode.ai/docs/cyber"
PLACEHOLDER_API_KEY = "your-api-key-here"

_PROVIDER_ALIASES = frozenset({"nodecode", "nodecode_ai"})
_OPENAI_DEFAULT_BASE_URLS = frozenset({
    "https://api.openai.com/v1",
    "https://api.openai.com",
})
_OPENAI_DEFAULT_MODELS = frozenset({"gpt-4o"})


class NodecodeError(RuntimeError):
    """Base class for Nodecode provider configuration and request failures."""


class NodecodeAuthError(NodecodeError):
    """The Nodecode gateway rejected the API key (HTTP 401)."""


def is_nodecode_provider(value: Optional[str]) -> bool:
    """Return True when ``value`` selects the named Nodecode provider."""
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return normalized in _PROVIDER_ALIASES


def _clean_secret(value: Any) -> str:
    candidate = str(value or "").strip()
    if not candidate or candidate == PLACEHOLDER_API_KEY:
        return ""
    return candidate


def effective_api_key(
    config: Optional[Mapping[str, Any]] = None,
    *,
    explicit_key: str = "",
) -> str:
    """Resolve the Nodecode API key with dedicated slot precedence.

    Precedence:
    1. ``NODECODE_API_KEY`` from ``config`` (which already reflects env overrides
       after ``load_config()``).
    2. ``explicit_key`` when non-empty and not the default placeholder.
    3. ``LLM_API_KEY`` from ``config`` when non-empty and not the placeholder.
    """
    cfg = config if config is not None else {}
    dedicated = _clean_secret(cfg.get("NODECODE_API_KEY"))
    if dedicated:
        return dedicated
    explicit = _clean_secret(explicit_key)
    if explicit:
        return explicit
    return _clean_secret(cfg.get("LLM_API_KEY"))


def _normalize_base_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.hostname == "api.nodecode.ai" and parsed.path.rstrip("/") == "":
        return f"{cleaned}/v1"
    return cleaned


def resolve_base_url(
    config: Optional[Mapping[str, Any]] = None,
    *,
    explicit_base_url: str = "",
) -> str:
    """Resolve the Nodecode OpenAI-compatible base URL.

    Honors ``NODECODE_API_BASE_URL`` first, then a non-default explicit or
    configured ``LLM_API_BASE_URL`` (preserving custom proxies and test
    servers), and otherwise defaults to ``https://api.nodecode.ai/v1``.
    """
    cfg = config if config is not None else {}
    dedicated = str(cfg.get("NODECODE_API_BASE_URL", "") or "").strip()
    if dedicated:
        return _normalize_base_url(dedicated)

    for candidate in (explicit_base_url, cfg.get("LLM_API_BASE_URL")):
        cleaned = str(candidate or "").strip().rstrip("/")
        if cleaned and cleaned.lower() not in _OPENAI_DEFAULT_BASE_URLS:
            return _normalize_base_url(cleaned)

    return DEFAULT_API_BASE


def resolve_model(
    config: Optional[Mapping[str, Any]] = None,
    *,
    explicit_model: str = "",
) -> str:
    """Resolve the Nodecode model ID, defaulting to ``nodecode-cyber-v1``."""
    cfg = config if config is not None else {}
    for candidate in (explicit_model, cfg.get("LLM_MODEL_NAME")):
        cleaned = str(candidate or "").strip()
        if cleaned and cleaned.lower() not in _OPENAI_DEFAULT_MODELS:
            return cleaned
    return DEFAULT_MODEL


def effective_model(config: Optional[Mapping[str, Any]] = None) -> str:
    """Return the effective model name for reporting and UI hints."""
    cfg = config if config is not None else {}
    if is_nodecode_provider(cfg.get("LLM_PROVIDER")):
        return resolve_model(cfg)
    return str(cfg.get("LLM_MODEL_NAME", "") or "")
