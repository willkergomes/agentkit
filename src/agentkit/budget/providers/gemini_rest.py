"""Reference stdlib Gemini REST adapter using x-goog-api-key header auth."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from ..models import (
    AccountProfile,
    ActualUsage,
    CallSpec,
    ErrorKind,
    ProviderCallError,
    ProviderError,
    ProviderResponse,
    RateLimitSnapshot,
    compute_cost_usd,
)

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


def _parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    cleaned = value.strip()
    try:
        return max(0.0, float(cleaned))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(cleaned)
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        ref = now or datetime.now(UTC)
        return max(0.0, (target.astimezone(UTC) - ref.astimezone(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


def _parse_reset_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip()
    try:
        epoch = float(cleaned)
        return datetime.fromtimestamp(epoch, tz=UTC)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(cleaned)
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        return None


def parse_rate_limit_headers(
    headers: Mapping[str, str] | None,
    *,
    now: datetime | None = None,
) -> RateLimitSnapshot:
    """Extract normalized rate-limit telemetry from case-insensitive HTTP headers."""
    if not headers:
        return RateLimitSnapshot()
    lower = {k.lower(): str(v) for k, v in headers.items()}

    retry_after = _parse_retry_after(lower.get("retry-after"), now=now)
    reset_at = (
        _parse_reset_datetime(lower.get("x-ratelimit-reset-requests"))
        or _parse_reset_datetime(lower.get("x-ratelimit-reset"))
    )

    return RateLimitSnapshot(
        remaining_requests_minute=_parse_int(
            lower.get("x-ratelimit-remaining-requests")
            or lower.get("x-ratelimit-remaining-rpm")
        ),
        remaining_tokens_minute=_parse_int(
            lower.get("x-ratelimit-remaining-tokens")
            or lower.get("x-ratelimit-remaining-tpm")
        ),
        remaining_requests_day=_parse_int(lower.get("x-ratelimit-remaining-rpd")),
        remaining_tokens_day=_parse_int(lower.get("x-ratelimit-remaining-tpd")),
        retry_after_sec=retry_after,
        reset_at_utc=reset_at,
        raw_headers=lower,
    )


def classify_gemini_error(
    status_code: int | None,
    body: str = "",
    headers: Mapping[str, str] | None = None,
) -> ProviderError:
    """Classify Gemini HTTP status, body, and headers into canonical ErrorKind."""
    rate_limits = parse_rate_limit_headers(headers)
    provider_code: str | None = None
    message = body.strip()[:500] or f"HTTP {status_code}"

    # Attempt structured Google RPC error parsing.
    try:
        parsed = json.loads(body) if body else {}
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            err_obj = parsed["error"]
            provider_code = str(err_obj.get("status") or "") or None
            if err_obj.get("message"):
                message = str(err_obj["message"])[:500]
    except (json.JSONDecodeError, TypeError, ValueError):
        provider_code = None

    haystack = f"{provider_code or ''} {body}".lower()

    if status_code in (401, 403):
        kind = ErrorKind.AUTH_ERROR
    elif status_code == 404:
        kind = ErrorKind.MODEL_NOT_FOUND
    elif status_code == 429:
        spend_cap_markers = (
            "spending cap",
            "spend cap",
            "monthly budget",
            "billing account",
            "billing",
            "prepayment",
        )
        daily_quota_markers = (
            "per day",
            "perday",
            "requests per day",
            "tokens per day",
            "daily quota",
            "rpd",
            "tpd",
        )
        if any(m in haystack for m in spend_cap_markers):
            kind = ErrorKind.FATAL_SPEND_CAP
        elif any(m in haystack for m in daily_quota_markers):
            kind = ErrorKind.FATAL_QUOTA_DAILY
        else:
            kind = ErrorKind.TRANSIENT_RATE_LIMIT
    elif status_code in (500, 502, 503, 504):
        kind = ErrorKind.PROVIDER_5XX
    elif status_code is not None and 400 <= status_code < 500:
        kind = ErrorKind.INVALID_REQUEST
    elif status_code is None:
        kind = ErrorKind.NETWORK
    else:
        kind = ErrorKind.PROVIDER_5XX if status_code >= 500 else ErrorKind.NETWORK

    return ProviderError(
        kind=kind,
        message=message,
        status_code=status_code,
        retry_after_sec=rate_limits.retry_after_sec,
        reset_at_utc=rate_limits.reset_at_utc,
        provider_code=provider_code,
        rate_limits=rate_limits,
    )


class GeminiRESTProvider:
    """Zero-dependency stdlib REST adapter for Google Gemini generateContent.

    Security invariant: API keys are passed strictly via the ``x-goog-api-key``
    HTTP header, never inside URL query strings.
    """

    name: str = "gemini"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_GEMINI_BASE_URL,
        timeout_sec: float = 120.0,
        user_agent: str = "agentkit-budget/0.1",
        max_inline_media_bytes: int = 4 * 1024 * 1024,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("api_key must be non-empty")
        if max_inline_media_bytes <= 0:
            raise ValueError(
                f"max_inline_media_bytes must be > 0, got {max_inline_media_bytes}"
            )
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout_sec = timeout_sec
        self._user_agent = user_agent
        self._max_inline_media_bytes = max_inline_media_bytes
        self._opener = opener or urllib.request.urlopen

    def build_url(self, model: str) -> str:
        """Build endpoint URL with zero credentials in query parameters."""
        return f"{self._base_url}/models/{model}:generateContent"

    def build_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
            "User-Agent": self._user_agent,
        }

    def build_payload(self, profile: AccountProfile, spec: CallSpec) -> dict[str, Any]:
        parts: list[dict[str, Any]] = []
        if spec.media_items:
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
                parts.append({"inlineData": {"mimeType": item.mime_type, "data": b64}})
        parts.append({"text": spec.prompt_text})
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": parts,
                }
            ]
        }
        if spec.system_text:
            payload["systemInstruction"] = {"parts": [{"text": spec.system_text}]}

        gen_config: dict[str, Any] = {}
        if profile.supports_thinking and spec.thinking_level != "NONE":
            gen_config["thinkingConfig"] = {"thinkingLevel": spec.thinking_level}
        if spec.metadata.get("response_mime_type"):
            gen_config["responseMimeType"] = str(spec.metadata["response_mime_type"])
        if gen_config:
            payload["generationConfig"] = gen_config
        return payload

    def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse:
        url = self.build_url(profile.model)
        body_bytes = json.dumps(self.build_payload(profile, spec)).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers=self.build_headers(),
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with self._opener(req, timeout=self._timeout_sec) as resp:
                resp_headers = dict(resp.headers.items()) if getattr(resp, "headers", None) else {}
                raw = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            err_headers = dict(exc.headers.items()) if getattr(exc, "headers", None) else {}
            raise ProviderCallError(
                classify_gemini_error(exc.code, err_body, err_headers)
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
        usage_meta = raw.get("usageMetadata") or {}
        prompt_tokens = int(usage_meta.get("promptTokenCount") or 0)
        cached_tokens = int(usage_meta.get("cachedContentTokenCount") or 0)
        uncached_input = max(0, prompt_tokens - cached_tokens)
        output_tokens = int(usage_meta.get("candidatesTokenCount") or 0)
        thinking_tokens = int(usage_meta.get("thoughtsTokenCount") or 0)

        cost_usd = compute_cost_usd(
            profile,
            input_tokens=uncached_input,
            cached_input_tokens=cached_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
        )
        usage = ActualUsage(
            input_tokens=uncached_input,
            output_tokens=output_tokens,
            cached_input_tokens=cached_tokens,
            thinking_tokens=thinking_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )

        candidates = raw.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text_chunks: list[str] = []
        fn_calls: list[dict[str, Any]] = []
        for part in parts:
            if "text" in part and not part.get("thought"):
                text_chunks.append(str(part["text"]))
            if "functionCall" in part:
                fn_calls.append(dict(part["functionCall"]))

        return ProviderResponse(
            text="\n".join(text_chunks).strip(),
            usage=usage,
            rate_limits=parse_rate_limit_headers(resp_headers),
            function_calls=tuple(fn_calls),
            raw=raw,
        )

    def classify_error(self, exc: BaseException) -> ProviderError:
        if isinstance(exc, ProviderCallError):
            return exc.error
        if isinstance(exc, urllib.error.HTTPError):
            body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            headers = dict(exc.headers.items()) if getattr(exc, "headers", None) else {}
            return classify_gemini_error(exc.code, body, headers)
        return ProviderError(
            kind=ErrorKind.NETWORK,
            message=str(exc) or exc.__class__.__name__,
            status_code=None,
        )
