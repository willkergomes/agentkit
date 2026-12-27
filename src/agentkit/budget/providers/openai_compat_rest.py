"""Stdlib REST adapter for OpenAI-compatible /chat/completions endpoints (cloud or local)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..models import (
    AccountProfile,
    ActualUsage,
    CallSpec,
    ErrorKind,
    ProviderCallError,
    ProviderError,
    ProviderResponse,
    compute_cost_usd,
)
from .gemini_rest import parse_rate_limit_headers

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


def classify_openai_error(
    status_code: int | None,
    body: str = "",
    headers: Mapping[str, str] | None = None,
) -> ProviderError:
    """Classify OpenAI-compatible HTTP status, body, and headers into canonical ErrorKind."""
    rate_limits = parse_rate_limit_headers(headers)
    provider_code: str | None = None
    message = body.strip()[:500] or f"HTTP {status_code}"
    err_type = ""

    try:
        parsed = json.loads(body) if body else {}
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            err_obj = parsed["error"]
            err_type = str(err_obj.get("type") or "")
            raw_code = err_obj.get("code")
            provider_code = str(raw_code or err_type or "") or None
            if err_obj.get("message"):
                message = str(err_obj["message"])[:500]
    except (json.JSONDecodeError, TypeError, ValueError):
        provider_code = None

    haystack = f"{provider_code or ''} {err_type} {body}".lower()

    if status_code in (401, 403):
        kind = ErrorKind.AUTH_ERROR
    elif status_code == 404:
        kind = ErrorKind.MODEL_NOT_FOUND
    elif status_code == 429:
        spend_cap_markers = (
            "insufficient_quota",
            "billing",
            "hard_limit",
            "spending cap",
            "spend cap",
            "monthly budget",
        )
        daily_quota_markers = (
            "per day",
            "requests per day",
            "tokens per day",
            "rpd",
            "tpd",
        )
        if any(m in haystack for m in spend_cap_markers):
            kind = ErrorKind.FATAL_SPEND_CAP
        elif any(m in haystack for m in daily_quota_markers):
            kind = ErrorKind.FATAL_QUOTA_DAILY
        else:
            kind = ErrorKind.TRANSIENT_RATE_LIMIT
    elif status_code is not None and 400 <= status_code < 500:
        kind = ErrorKind.INVALID_REQUEST
    elif status_code is not None and status_code >= 500:
        kind = ErrorKind.PROVIDER_5XX
    else:
        kind = ErrorKind.NETWORK

    return ProviderError(
        kind=kind,
        message=message,
        status_code=status_code,
        retry_after_sec=rate_limits.retry_after_sec,
        reset_at_utc=rate_limits.reset_at_utc,
        provider_code=provider_code,
        rate_limits=rate_limits,
    )


class OpenAICompatibleRESTProvider:
    """Zero-dependency stdlib adapter for OpenAI-compatible Chat Completions APIs.

    Works with OpenAI, llama-server, Ollama, LM Studio, vLLM, and OpenRouter.
    Security invariant: API keys are sent strictly via ``Authorization: Bearer``
    header and omitted cleanly when ``api_key`` is None/empty for local servers.
    """

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_OPENAI_BASE_URL,
        api_key: str | None = None,
        provider_name: str = "openai",
        timeout_sec: float = 120.0,
        user_agent: str = "agentkit-budget/0.3",
        max_inline_media_bytes: int = 4 * 1024 * 1024,
        fallback_on_response_format_error: bool = False,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        if max_inline_media_bytes <= 0:
            raise ValueError(
                f"max_inline_media_bytes must be > 0, got {max_inline_media_bytes}"
            )
        self.name = provider_name
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_sec = timeout_sec
        self._user_agent = user_agent
        self._max_inline_media_bytes = max_inline_media_bytes
        self._fallback_on_response_format_error = fallback_on_response_format_error
        self._opener = opener or urllib.request.urlopen

    def build_url(self) -> str:
        """Build chat completions endpoint URL with zero credentials in query parameters."""
        return f"{self._base_url}/chat/completions"

    def build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": self._user_agent,
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def build_payload(self, profile: AccountProfile, spec: CallSpec) -> dict[str, Any]:
        user_content: str | list[dict[str, Any]]
        if spec.media_items:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": spec.prompt_text}]
            total_bytes = 0
            for item in spec.media_items:
                b64 = item.to_base64()
                if b64 is None:
                    raise ValueError(
                        "MediaItem requires data_bytes or inline_b64 for inline provider invocation"
                    )
                total_bytes += item.encoded_size_bytes()
                if total_bytes > self._max_inline_media_bytes:
                    raise ValueError(
                        f"Inline media payload ({total_bytes} bytes) exceeds "
                        f"max_inline_media_bytes ({self._max_inline_media_bytes})"
                    )
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{item.mime_type};base64,{b64}"},
                    }
                )
            user_content = content_parts
        else:
            user_content = spec.prompt_text

        messages: list[dict[str, Any]] = []
        if spec.system_text:
            messages.append({"role": "system", "content": spec.system_text})
        messages.append({"role": "user", "content": user_content})

        payload: dict[str, Any] = {
            "model": profile.model,
            "messages": messages,
        }
        meta = spec.metadata
        if "temperature" in meta and meta["temperature"] is not None:
            payload["temperature"] = float(meta["temperature"])
        if "max_tokens" in meta and meta["max_tokens"] is not None:
            payload["max_tokens"] = int(meta["max_tokens"])
        if "cache_prompt" in meta and meta["cache_prompt"] is not None:
            payload["cache_prompt"] = bool(meta["cache_prompt"])
        if "seed" in meta and meta["seed"] is not None:
            payload["seed"] = int(meta["seed"])
        stop = meta.get("stop")
        if (
            stop is not None
            and isinstance(stop, Sequence)
            and not isinstance(stop, (str, bytes))
            and len(stop) > 0
        ):
            payload["stop"] = [str(s) for s in stop]
        if "response_format" in meta and isinstance(meta["response_format"], dict):
            payload["response_format"] = dict(meta["response_format"])
        elif meta.get("response_mime_type") == "application/json":
            payload["response_format"] = {"type": "json_object"}
        return payload

    def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse:
        url = self.build_url()
        payload = self.build_payload(profile, spec)
        headers = self.build_headers()
        t0 = time.monotonic()
        retried_without_format = False
        while True:
            body_bytes = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body_bytes,
                headers=headers,
                method="POST",
            )
            try:
                with self._opener(req, timeout=self._timeout_sec) as resp:
                    resp_headers = (
                        dict(resp.headers.items()) if getattr(resp, "headers", None) else {}
                    )
                    raw = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if (
                    not retried_without_format
                    and self._fallback_on_response_format_error
                    and "response_format" in payload
                    and exc.code in (400, 422)
                ):
                    if hasattr(exc, "close"):
                        exc.close()
                    payload = dict(payload)
                    payload.pop("response_format", None)
                    retried_without_format = True
                    continue
                err_body = (
                    exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
                )
                err_headers = dict(exc.headers.items()) if getattr(exc, "headers", None) else {}
                raise ProviderCallError(
                    classify_openai_error(exc.code, err_body, err_headers)
                ) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise ProviderCallError(self.classify_error(exc)) from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        return self._parse_response(profile, raw, resp_headers, latency_ms)

    def _parse_response(
        self,
        profile: AccountProfile,
        raw: dict[str, Any],
        resp_headers: Mapping[str, str],
        latency_ms: int,
    ) -> ProviderResponse:
        usage_meta = raw.get("usage") or {}
        prompt_tokens = int(usage_meta.get("prompt_tokens") or 0)
        prompt_details = usage_meta.get("prompt_tokens_details") or {}
        cached_tokens = int(prompt_details.get("cached_tokens") or 0)
        if cached_tokens <= 0:
            timings = raw.get("timings")
            if isinstance(timings, Mapping) and timings.get("cache_n") is not None:
                cached_tokens = int(timings["cache_n"])
        cached_tokens = max(0, cached_tokens)
        uncached_input = max(0, prompt_tokens - cached_tokens)

        completion_tokens = int(usage_meta.get("completion_tokens") or 0)
        completion_details = usage_meta.get("completion_tokens_details") or {}
        reasoning_tokens = int(completion_details.get("reasoning_tokens") or 0)
        output_tokens = max(0, completion_tokens - reasoning_tokens)

        cost_usd = compute_cost_usd(
            profile,
            input_tokens=uncached_input,
            cached_input_tokens=cached_tokens,
            output_tokens=output_tokens,
            thinking_tokens=reasoning_tokens,
        )
        usage = ActualUsage(
            input_tokens=uncached_input,
            output_tokens=output_tokens,
            cached_input_tokens=cached_tokens,
            thinking_tokens=reasoning_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )

        choices = raw.get("choices") or []
        message = choices[0].get("message", {}) if choices else {}
        content = message.get("content")
        text = str(content).strip() if content is not None else ""
        tool_calls_raw = message.get("tool_calls") or ()
        fn_calls = tuple(dict(tc) for tc in tool_calls_raw if isinstance(tc, Mapping))

        return ProviderResponse(
            text=text,
            usage=usage,
            rate_limits=parse_rate_limit_headers(resp_headers),
            function_calls=fn_calls,
            raw=raw,
        )

    def classify_error(self, exc: BaseException) -> ProviderError:
        if isinstance(exc, ProviderCallError):
            return exc.error
        if isinstance(exc, urllib.error.HTTPError):
            body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            headers = dict(exc.headers.items()) if getattr(exc, "headers", None) else {}
            return classify_openai_error(exc.code, body, headers)
        return ProviderError(
            kind=ErrorKind.NETWORK,
            message=str(exc) or exc.__class__.__name__,
            status_code=None,
        )
