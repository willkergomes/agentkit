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
