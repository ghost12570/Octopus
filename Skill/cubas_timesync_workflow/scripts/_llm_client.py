"""Self-contained LLM client used by the cubas_timesync_workflow skill.

Reads connection info from environment variables (or, when running inside
SARA, transparently defers to ``agent.llm_factory.create_llm``).  Having
this shim *inside* the skill folder is what lets the skill be copied into
``.cursor/skills/`` or ``.claude/skills/`` without dragging SARA code along.

Environment variables (searched in order, first non-empty wins):

- ``LLM_API_KEY`` / ``OPENAI_API_KEY``       — required
- ``LLM_BASE_URL`` / ``OPENAI_BASE_URL``     — required
- ``LLM_MODEL``   / ``OPENAI_MODEL``         — required
- ``LLM_TEMP``                                — optional (default 0.3)
- ``LLM_SSL_VERIFY``                          — optional (default true)
- ``LLM_USE_SYSTEM_PROXY``                    — optional (default true)
- ``LLM_REQUEST_TIMEOUT``                     — optional (default 90s; per-call
  HTTP timeout passed to ChatOpenAI as BOTH ``timeout=`` and
  ``request_timeout=`` for langchain version-resilience — NOTES.md
  #32 / #33). Without this cap, a single hung chunk in
  ``cantsyn_llm_extractor._extract_pipeline`` drags the whole
  subprocess past SARA's framework timeout (120s default, but LLM
  callers often pass ``timeout=300``) and the user gets a vague
  "tool timed out". 90s is enough headroom for a Qwen3.5 reasoning
  chunk on a sluggish day (60s was real-world borderline — 2026-05-14
  user trace showed ~50s/chunk legitimate runs near the cap); bump
  higher only for genuinely slow gateways.
- ``LLM_MAX_RETRIES``                         — optional (default 1; was 2
  pre-2026-05-14). NOTES.md #32: with the original ``max_retries=2``
  a hung chunk multiplied wall time by 3 (initial + 2 retries × 60s
  timeout = 180s minimum), making single-chunk failures look like
  a script-wide hang. ``1`` retry is the right balance — transient
  network blip recovers, true outage fails fast.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger("timesync.llm_client")


def _env_first(*names: str, default: Optional[str] = None) -> Optional[str]:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return default


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in ("false", "0", "no", "off")


def create_llm(config_profile: Optional[str] = None):
    """Return a LangChain chat-model client.

    If SARA's ``agent.llm_factory`` is importable (i.e. we're running inside
    a SARA checkout), we defer to it so that ``config/llm_config.yaml`` and
    ``config/.env.local`` keep working.  Otherwise we build a plain
    ``ChatOpenAI`` from environment variables — the setup Cursor / Claude
    Code users need.
    """
    try:
        from agent.llm_factory import create_llm as _sara_create  # type: ignore
        return _sara_create(config_profile=config_profile)
    except Exception:
        pass

    api_key = _env_first("LLM_API_KEY", "OPENAI_API_KEY")
    base_url = _env_first("LLM_BASE_URL", "OPENAI_BASE_URL")
    model = _env_first("LLM_MODEL", "OPENAI_MODEL")
    if not (api_key and base_url and model):
        raise RuntimeError(
            "LLM 配置缺失：请设置 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 环境变量 "
            "(or OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL)."
        )

    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise RuntimeError(
            "langchain_openai 未安装。请执行 `pip install langchain-openai`"
        ) from exc

    try:
        temperature = float(os.environ.get("LLM_TEMP", "0.3"))
    except ValueError:
        temperature = 0.3

    ssl_verify = _bool_env("LLM_SSL_VERIFY", True)
    use_system_proxy = _bool_env("LLM_USE_SYSTEM_PROXY", True)

    # NOTES.md #32 / #33 (2026-05-14): per-request timeout + retry caps
    # so one hung chunk can't drag the whole subprocess past SARA's
    # framework timeout. Default raised from 60s to 90s after the
    # 2026-05-14 user trace showed legitimate Qwen3.5 reasoning
    # chunks running ~50s — 60s timeout was right at the boundary.
    try:
        request_timeout = float(os.environ.get("LLM_REQUEST_TIMEOUT", "90"))
    except ValueError:
        request_timeout = 90.0
    try:
        max_retries = int(os.environ.get("LLM_MAX_RETRIES", "1"))
    except ValueError:
        max_retries = 1

    # NOTES.md #33 (2026-05-14): pass BOTH ``timeout=`` and
    # ``request_timeout=`` to ChatOpenAI for langchain version
    # resilience. Verified langchain-openai==1.1.13 accepts
    # ``timeout=`` as an alias mapped to the ``request_timeout``
    # field, but we don't trust that to stay stable across versions
    # — passing both is harmless (Pydantic dedups, last-wins).
    kwargs: dict = dict(
        api_key=api_key,
        base_url=base_url,
        model=model,
        temperature=temperature,
        max_retries=max_retries,
        timeout=request_timeout,
        request_timeout=request_timeout,
    )

    if (not ssl_verify) or (not use_system_proxy):
        try:
            import httpx
            client_kwargs: dict = {}
            if not ssl_verify:
                client_kwargs["verify"] = False
            if not use_system_proxy:
                client_kwargs["trust_env"] = False
            kwargs["http_client"] = httpx.Client(**client_kwargs)
            kwargs["http_async_client"] = httpx.AsyncClient(**client_kwargs)
        except ImportError:
            logger.warning("httpx not installed; ignoring SSL/proxy overrides")

    return ChatOpenAI(**kwargs)