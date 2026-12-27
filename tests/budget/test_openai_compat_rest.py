"""Offline unit tests for OpenAICompatibleRESTProvider and classify_openai_error."""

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
    LLMProvider,
    MediaItem,
    ProviderCallError,
)
from agentkit.budget.providers import (
    OpenAICompatibleRESTProvider,
    classify_openai_error,
)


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
        profile_id="p-oai",
        provider="openai",
        account_id="acct-1",
        model="gpt-4o-mini",
        tier="paid",
        input_cost_per_1m=1.00,
        cached_input_cost_per_1m=0.50,
        output_cost_per_1m=4.00,
        thinking_cost_per_1m=8.00,
        supports_thinking=True,
    )


def test_protocol_conformance_security_and_local_mode() -> None:
    cloud = OpenAICompatibleRESTProvider(api_key="sk-test")
    assert isinstance(cloud, LLMProvider)
    assert "?" not in cloud.build_url()
    assert "sk-test" not in cloud.build_url()
    assert cloud.build_headers()["Authorization"] == "Bearer sk-test"

    local = OpenAICompatibleRESTProvider(
        base_url="http://localhost:8080/v1/",
        api_key=None,
        provider_name="llama_local",
    )
    assert local.name == "llama_local"
    assert local.build_url() == "http://localhost:8080/v1/chat/completions"
    assert "Authorization" not in local.build_headers()


def test_mocked_opener_parses_content_tool_calls_usage_and_headers() -> None:
    captured: dict[str, Any] = {}

    def fake_opener(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode("utf-8")) if req.data else {}
        captured["timeout"] = timeout
        return _FakeHTTPResponse(
            body={
                "choices": [
                    {
                        "message": {
                            "content": '{"status": "ok"}',
                            "tool_calls": [
                                {"id": "call_1", "type": "function", "function": {"name": "ping"}}
                            ],
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 500,
                    "prompt_tokens_details": {"cached_tokens": 300},
                    "completion_tokens_details": {"reasoning_tokens": 200},
                },
            },
            headers={
                "x-ratelimit-remaining-requests": "42",
                "x-ratelimit-remaining-tokens": "12000",
                "Retry-After": "3",
            },
        )

    provider = OpenAICompatibleRESTProvider(
        api_key="sk-live",
        timeout_sec=22.0,
        opener=fake_opener,
    )
    spec = CallSpec(
        task_type="extract",
        system_text="Return JSON.",
        prompt_text="Go",
        metadata={"temperature": 0.1, "max_tokens": 256, "response_mime_type": "application/json"},
    )
    resp = provider.invoke(_profile(), spec)

    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["headers"].get("Authorization") == "Bearer sk-live"
    assert captured["timeout"] == 22.0
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert captured["body"]["temperature"] == 0.1
    assert captured["body"]["max_tokens"] == 256

    assert resp.text == '{"status": "ok"}'
    assert len(resp.function_calls) == 1
    assert resp.function_calls[0]["id"] == "call_1"
    # uncached = 1000 - 300 = 700; output = 500 - 200 = 300; thinking = 200
    assert resp.usage.input_tokens == 700
    assert resp.usage.cached_input_tokens == 300
    assert resp.usage.output_tokens == 300
    assert resp.usage.thinking_tokens == 200
    expected_cost = (
        (700 / 1_000_000.0) * 1.00
        + (300 / 1_000_000.0) * 0.50
        + (300 / 1_000_000.0) * 4.00
        + (200 / 1_000_000.0) * 8.00
    )
    assert resp.usage.cost_usd == pytest.approx(expected_cost)
    assert resp.rate_limits.remaining_requests_minute == 42
    assert resp.rate_limits.remaining_tokens_minute == 12000
    assert resp.rate_limits.retry_after_sec == 3.0


@pytest.mark.parametrize(
    ("status", "body", "expected_kind"),
    [
        (400, '{"error":{"type":"invalid_request_error","message":"bad param"}}', ErrorKind.INVALID_REQUEST),
        (401, '{"error":{"message":"invalid api key"}}', ErrorKind.AUTH_ERROR),
        (403, '{"error":{"message":"forbidden"}}', ErrorKind.AUTH_ERROR),
        (404, '{"error":{"message":"model not found"}}', ErrorKind.MODEL_NOT_FOUND),
        (429, '{"error":{"code":"insufficient_quota","message":"quota exceeded"}}', ErrorKind.FATAL_SPEND_CAP),
        (429, '{"error":{"message":"requests per day limit reached"}}', ErrorKind.FATAL_QUOTA_DAILY),
        (429, '{"error":{"message":"Rate limit reached for RPM"}}', ErrorKind.TRANSIENT_RATE_LIMIT),
        (502, '{"error":{"message":"bad gateway"}}', ErrorKind.PROVIDER_5XX),
    ],
)
def test_classify_openai_error_matrix(status: int, body: str, expected_kind: ErrorKind) -> None:
    err = classify_openai_error(status, body, {"Retry-After": "9"})
    assert err.kind == expected_kind
    assert err.status_code == status
    assert err.retry_after_sec == 9.0


def test_invoke_wraps_http_network_and_rejects_media() -> None:
    def http_err(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        hdrs = Message()
        hdrs["Retry-After"] = "4"
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            hdrs,
            io.BytesIO(b'{"error":{"message":"RPM exceeded"}}'),
        )

    prov_http = OpenAICompatibleRESTProvider(api_key="k", opener=http_err)
    with pytest.raises(ProviderCallError) as exc_info:
        prov_http.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert exc_info.value.error.kind == ErrorKind.TRANSIENT_RATE_LIMIT
    assert exc_info.value.error.retry_after_sec == 4.0

    def url_err(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        raise urllib.error.URLError("refused")

    prov_net = OpenAICompatibleRESTProvider(opener=url_err)
    with pytest.raises(ProviderCallError) as net_info:
        prov_net.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert net_info.value.error.kind == ErrorKind.NETWORK

    def timeout_err(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        raise TimeoutError("timed out")

    prov_to = OpenAICompatibleRESTProvider(opener=timeout_err)
    with pytest.raises(ProviderCallError) as to_info:
        prov_to.invoke(_profile(), CallSpec(task_type="qa", prompt_text="hi"))
    assert to_info.value.error.kind == ErrorKind.NETWORK

    with pytest.raises(ValueError, match="data_bytes or inline_b64"):
        prov_http.build_payload(
            _profile(),
            CallSpec(
                task_type="vision",
                prompt_text="see",
                media_items=(MediaItem(kind="image", width=128, height=128),),
            ),
        )


def test_build_payload_inline_base64_and_size_limit() -> None:
    import base64

    provider = OpenAICompatibleRESTProvider(api_key="k", max_inline_media_bytes=16)
    # Plain string preserved when media_items is empty.
    plain = provider.build_payload(_profile(), CallSpec(task_type="chat", prompt_text="hello"))
    assert plain["messages"][0]["content"] == "hello"

    # Inline bytes -> data URI array.
    raw_img = b"\x89PNGtest"
    b64 = base64.b64encode(raw_img).decode("ascii")
    mm = provider.build_payload(
        _profile(),
        CallSpec(
            task_type="vision",
            prompt_text="describe",
            media_items=(MediaItem(kind="image", mime_type="image/png", data_bytes=raw_img),),
        ),
    )
    assert mm["messages"][0]["content"] == [
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
    ]

    # Exceeds max_inline_media_bytes -> ValueError.
    with pytest.raises(ValueError, match="max_inline_media_bytes"):
        provider.build_payload(
            _profile(),
            CallSpec(
                task_type="vision",
                prompt_text="describe",
                media_items=(MediaItem(kind="image", inline_b64=base64.b64encode(b"x" * 32).decode("ascii")),),
            ),
        )


def test_build_payload_cache_prompt_seed_stop_metadata() -> None:
    provider = OpenAICompatibleRESTProvider(api_key=None)
    spec = CallSpec(
        task_type="code",
        prompt_text="fix",
        metadata={
            "cache_prompt": True,
            "seed": 42,
            "stop": ("END", "###"),
        },
    )
    payload = provider.build_payload(_profile(), spec)
    assert payload["cache_prompt"] is True
    assert payload["seed"] == 42
    assert payload["stop"] == ["END", "###"]

    # None, empty sequence, and str/bytes stop values are ignored.
    spec_ignored = CallSpec(
        task_type="code",
        prompt_text="fix",
        metadata={"cache_prompt": None, "seed": None, "stop": "NOT_A_SEQ"},
    )
    payload_ignored = provider.build_payload(_profile(), spec_ignored)
    assert "cache_prompt" not in payload_ignored
    assert "seed" not in payload_ignored
    assert "stop" not in payload_ignored

    payload_empty_stop = provider.build_payload(
        _profile(), CallSpec(task_type="code", prompt_text="fix", metadata={"stop": []})
    )
    assert "stop" not in payload_empty_stop


def test_parse_response_timings_cache_n_fallback() -> None:
    def opener_timings(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        return _FakeHTTPResponse(
            body={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 20},
                "timings": {"cache_n": 350},
            }
        )

    resp = OpenAICompatibleRESTProvider(opener=opener_timings).invoke(
        _profile(), CallSpec(task_type="qa", prompt_text="hi")
    )
    assert resp.usage.cached_input_tokens == 350
    assert resp.usage.input_tokens == 150

    # Negative cache_n clamps to 0; non-zero prompt_tokens_details.cached_tokens takes precedence.
    def opener_negative(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        return _FakeHTTPResponse(
            body={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 10,
                    "prompt_tokens_details": {"cached_tokens": 0},
                },
                "timings": {"cache_n": -5},
            }
        )

    resp_neg = OpenAICompatibleRESTProvider(opener=opener_negative).invoke(
        _profile(), CallSpec(task_type="qa", prompt_text="hi")
    )
    assert resp_neg.usage.cached_input_tokens == 0
    assert resp_neg.usage.input_tokens == 100

    def opener_precedence(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        return _FakeHTTPResponse(
            body={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 10,
                    "prompt_tokens_details": {"cached_tokens": 80},
                },
                "timings": {"cache_n": 150},
            }
        )

    resp_prec = OpenAICompatibleRESTProvider(opener=opener_precedence).invoke(
        _profile(), CallSpec(task_type="qa", prompt_text="hi")
    )
    assert resp_prec.usage.cached_input_tokens == 80
    assert resp_prec.usage.input_tokens == 120


@pytest.mark.parametrize("status_code", [400, 422])
def test_fallback_on_response_format_error_retries_once_on_400_and_422(status_code: int) -> None:
    payloads: list[dict[str, Any]] = []

    def opener(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        body = json.loads(req.data.decode("utf-8")) if req.data else {}
        payloads.append(body)
        if len(payloads) == 1:
            raise urllib.error.HTTPError(
                req.full_url,
                status_code,
                "Format Unsupported",
                Message(),
                io.BytesIO(b'{"error":{"message":"response_format not supported"}}'),
            )
        return _FakeHTTPResponse(
            body={
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            }
        )

    provider = OpenAICompatibleRESTProvider(
        fallback_on_response_format_error=True, opener=opener
    )
    resp = provider.invoke(
        _profile(),
        CallSpec(
            task_type="extract",
            prompt_text="go",
            metadata={"response_format": {"type": "json_schema"}},
        ),
    )
    assert resp.text == '{"ok": true}'
    assert len(payloads) == 2
    assert "response_format" in payloads[0]
    assert "response_format" not in payloads[1]


def test_fallback_on_response_format_error_disabled_and_retry_failure() -> None:
    attempts = 0

    def always_400(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        nonlocal attempts
        attempts += 1
        raise urllib.error.HTTPError(
            req.full_url,
            400,
            "Bad Request",
            Message(),
            io.BytesIO(b'{"error":{"message":"still bad"}}'),
        )

    spec = CallSpec(
        task_type="extract",
        prompt_text="go",
        metadata={"response_format": {"type": "json_object"}},
    )

    # Disabled by default -> no retry (1 attempt).
    with pytest.raises(ProviderCallError) as exc_disabled:
        OpenAICompatibleRESTProvider(opener=always_400).invoke(_profile(), spec)
    assert exc_disabled.value.error.kind == ErrorKind.INVALID_REQUEST
    assert attempts == 1

    # Enabled -> exactly 1 retry (2 total attempts), then raises ProviderCallError.
    attempts = 0
    with pytest.raises(ProviderCallError) as exc_retry:
        OpenAICompatibleRESTProvider(
            fallback_on_response_format_error=True, opener=always_400
        ).invoke(_profile(), spec)
    assert exc_retry.value.error.kind == ErrorKind.INVALID_REQUEST
    assert attempts == 2

    # Non-400/422 status does NOT retry even when enabled.
    attempts = 0

    def always_500(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        nonlocal attempts
        attempts += 1
        raise urllib.error.HTTPError(
            req.full_url, 500, "Server Error", Message(), io.BytesIO(b'{"error":{"message":"err"}}')
        )

    with pytest.raises(ProviderCallError) as exc_500:
        OpenAICompatibleRESTProvider(
            fallback_on_response_format_error=True, opener=always_500
        ).invoke(_profile(), spec)
    assert exc_500.value.error.kind == ErrorKind.PROVIDER_5XX
    assert attempts == 1
