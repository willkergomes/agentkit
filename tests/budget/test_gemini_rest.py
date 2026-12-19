"""Offline unit tests for GeminiRESTProvider and error/header classification."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from typing import Any, Self

import pytest

from agentkit.budget import (
    AccountProfile,
    CallSpec,
    ErrorKind,
    MediaItem,
    ProviderCallError,
)
from agentkit.budget.providers import GeminiRESTProvider, classify_gemini_error


class _FakeHTTPResponse:
    def __init__(self, body: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        self._payload = json.dumps(body).encode("utf-8")
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


def _profile() -> AccountProfile:
    return AccountProfile(
        profile_id="p-gem",
        provider="gemini",
        account_id="acct-1",
        model="gemini-2.5-flash",
        tier="paid",
        input_cost_per_1m=1.00,
        cached_input_cost_per_1m=0.25,
        output_cost_per_1m=4.00,
        thinking_cost_per_1m=6.00,
        supports_thinking=True,
    )


def test_security_header_auth_and_no_query_key() -> None:
    provider = GeminiRESTProvider(api_key="super-secret-key")
    url = provider.build_url("gemini-2.5-flash")
    headers = provider.build_headers()

    assert "?" not in url
    assert "super-secret-key" not in url
    assert headers["x-goog-api-key"] == "super-secret-key"


def test_mocked_opener_parses_usage_cached_thinking_function_call_and_headers() -> None:
    captured: dict[str, Any] = {}

    def fake_opener(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["timeout"] = timeout
        return _FakeHTTPResponse(
            body={
                "usageMetadata": {
                    "promptTokenCount": 1000,
                    "cachedContentTokenCount": 400,
                    "candidatesTokenCount": 150,
                    "thoughtsTokenCount": 250,
                },
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {"text": "Final answer."},
                                {"functionCall": {"name": "lookup", "args": {"id": 42}}},
                            ]
                        }
                    }
                ],
            },
            headers={
                "x-ratelimit-remaining-requests": "9",
                "x-ratelimit-remaining-tokens": "90000",
                "Retry-After": "5",
            },
        )

    provider = GeminiRESTProvider(api_key="k123", timeout_sec=33.0, opener=fake_opener)
    spec = CallSpec(task_type="qa", system_text="Be concise.", prompt_text="Hi", thinking_level="LOW")
    resp = provider.invoke(_profile(), spec)

    assert "k123" not in captured["url"]
    assert captured["headers"].get("X-goog-api-key") == "k123"
    assert captured["timeout"] == 33.0

    assert resp.text == "Final answer."
    assert resp.function_calls == ({"name": "lookup", "args": {"id": 42}},)
    # uncached = promptTokenCount (1000) - cachedContentTokenCount (400) = 600
    assert resp.usage.input_tokens == 600
    assert resp.usage.cached_input_tokens == 400
    assert resp.usage.output_tokens == 150
    assert resp.usage.thinking_tokens == 250
    expected_cost = (
        (600 / 1_000_000.0) * 1.00
        + (400 / 1_000_000.0) * 0.25
        + (150 / 1_000_000.0) * 4.00
        + (250 / 1_000_000.0) * 6.00
    )
    assert resp.usage.cost_usd == pytest.approx(expected_cost)
    assert resp.rate_limits.remaining_requests_minute == 9
    assert resp.rate_limits.remaining_tokens_minute == 90000
    assert resp.rate_limits.retry_after_sec == 5.0


@pytest.mark.parametrize(
    ("status", "body", "expected_kind"),
    [
        (400, '{"error": {"status": "INVALID_ARGUMENT", "message": "bad field"}}', ErrorKind.INVALID_REQUEST),
        (401, '{"error": {"status": "UNAUTHENTICATED"}}', ErrorKind.AUTH_ERROR),
        (403, '{"error": {"status": "PERMISSION_DENIED"}}', ErrorKind.AUTH_ERROR),
        (404, '{"error": {"status": "NOT_FOUND"}}', ErrorKind.MODEL_NOT_FOUND),
        (429, '{"error": {"status": "RESOURCE_EXHAUSTED", "message": "RPM limit hit"}}', ErrorKind.TRANSIENT_RATE_LIMIT),
        (429, '{"error": {"status": "RESOURCE_EXHAUSTED", "message": "Requests per day exceeded"}}', ErrorKind.FATAL_QUOTA_DAILY),
        (429, '{"error": {"status": "RESOURCE_EXHAUSTED", "message": "Monthly spending cap exceeded"}}', ErrorKind.FATAL_SPEND_CAP),
        (503, '{"error": {"status": "UNAVAILABLE"}}', ErrorKind.PROVIDER_5XX),
    ],
)
def test_classify_gemini_error_matrix(status: int, body: str, expected_kind: ErrorKind) -> None:
    err = classify_gemini_error(status, body, {"Retry-After": "15"})
    assert err.kind == expected_kind
    assert err.status_code == status
    assert err.retry_after_sec == 15.0


def test_invoke_wraps_http_and_network_errors() -> None:
    def http_error_opener(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        hdrs = Message()
        hdrs["Retry-After"] = "7"
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            hdrs,
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"RPM"}}'),
        )

    prov_http = GeminiRESTProvider(api_key="k", opener=http_error_opener)
    with pytest.raises(ProviderCallError) as exc_info:
        prov_http.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert exc_info.value.error.kind == ErrorKind.TRANSIENT_RATE_LIMIT
    assert exc_info.value.error.retry_after_sec == 7.0

    def net_error_opener(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        raise urllib.error.URLError("connection reset")

    prov_net = GeminiRESTProvider(api_key="k", opener=net_error_opener)
    with pytest.raises(ProviderCallError) as net_info:
        prov_net.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert net_info.value.error.kind == ErrorKind.NETWORK

    def timeout_opener(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        raise TimeoutError("timed out")

    prov_timeout = GeminiRESTProvider(api_key="k", opener=timeout_opener)
    with pytest.raises(ProviderCallError) as to_info:
        prov_timeout.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert to_info.value.error.kind == ErrorKind.NETWORK


def test_build_payload_inline_base64_and_validation() -> None:
    import base64

    provider = GeminiRESTProvider(api_key="k", max_inline_media_bytes=16)
    raw_img = b"\x89PNGtest"
    spec_bytes = CallSpec(
        task_type="vision",
        prompt_text="describe",
        media_items=(MediaItem(kind="image", mime_type="image/png", data_bytes=raw_img),),
    )
    payload = provider.build_payload(_profile(), spec_bytes)
    parts = payload["contents"][0]["parts"]
    assert parts[0] == {
        "inlineData": {
            "mimeType": "image/png",
            "data": base64.b64encode(raw_img).decode("ascii"),
        }
    }
    assert parts[1] == {"text": "describe"}

    # Missing bytes and inline_b64 -> ValueError.
    with pytest.raises(ValueError, match="data_bytes or inline_b64"):
        provider.build_payload(
            _profile(),
            CallSpec(
                task_type="vision",
                prompt_text="describe",
                media_items=(MediaItem(kind="image", width=64, height=64),),
            ),
        )

    # Exceeds max_inline_media_bytes -> ValueError.
    with pytest.raises(ValueError, match="max_inline_media_bytes"):
        provider.build_payload(
            _profile(),
            CallSpec(
                task_type="vision",
                prompt_text="describe",
                media_items=(MediaItem(kind="image", data_bytes=b"x" * 32),),
            ),
        )
