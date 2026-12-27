"""Offline unit tests for LlamaServerClient, HttpTransport, duck-typed clients, and urllib."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from email.message import Message
from typing import Any, Self

import pytest

from agentkit.budget import SamplingParams
from agentkit.budget.providers import (
    DEFAULT_LLAMA_BASE_URL,
    DEFAULT_UNATTENDED_MAX_TOKENS,
    DEFAULT_UNATTENDED_TIMEOUT_SECONDS,
    HttpResponse,
    HttpTransport,
    LlamaServerClient,
    ServerLiveTelemetry,
    ServerProps,
)
from agentkit.budget.providers import llama_server as llama_mod


class _FakeTransport:
    """In-memory HttpTransport recording every request."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "json": dict(json_body) if json_body is not None else None,
                "headers": dict(headers or {}),
                "timeout": timeout,
            }
        )
        return self._handler(method, url, json_body, headers, timeout)  # type: ignore[no-any-return]


class _FakeDuckResponse:
    def __init__(
        self,
        status_code: int,
        *,
        content: bytes | None = None,
        text: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self.text = text
        self.headers = headers or {}


class _FakeDuckClient:
    """httpx.Client-shaped fake exposing only .get() and .post()."""

    def __init__(self, get_fn: Any = None, post_fn: Any = None) -> None:
        self._get_fn = get_fn
        self._post_fn = post_fn
        self.calls: list[dict[str, Any]] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> _FakeDuckResponse:
        self.calls.append({"method": "GET", "url": url, "headers": headers or {}, "timeout": timeout})
        return self._get_fn(url)  # type: ignore[no-any-return]

    def post(
        self,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> _FakeDuckResponse:
        self.calls.append(
            {"method": "POST", "url": url, "json": json, "headers": headers or {}, "timeout": timeout}
        )
        return self._post_fn(url, json)  # type: ignore[no-any-return]


class _FakeUrllibResp:
    def __init__(self, status: int, payload: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._payload = payload
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


def _json_resp(status: int, data: Any) -> HttpResponse:
    return HttpResponse(
        status_code=status,
        body=json.dumps(data).encode("utf-8"),
        headers={"content-type": "application/json"},
    )


def test_defaults_protocol_security_and_with_sampling() -> None:
    assert DEFAULT_LLAMA_BASE_URL == "http://127.0.0.1:8080/v1"
    assert DEFAULT_UNATTENDED_TIMEOUT_SECONDS == 180.0
    assert DEFAULT_UNATTENDED_MAX_TOKENS == 1536

    transport = _FakeTransport(lambda *_: _json_resp(200, {"data": []}))
    assert isinstance(transport, HttpTransport)

    no_key = LlamaServerClient(base_url="http://127.0.0.1:8080/v1/", http_client=transport)
    assert no_key.base_url == "http://127.0.0.1:8080/v1"
    assert no_key.origin == "http://127.0.0.1:8080"
    assert no_key.check_health() is True
    assert "Authorization" not in transport.calls[0]["headers"]

    blank_key = LlamaServerClient(api_key="   ", http_client=transport)
    assert blank_key.check_health() is True
    assert "Authorization" not in transport.calls[1]["headers"]

    with_key = LlamaServerClient(
        base_url="http://127.0.0.1:9000/v1",
        model="qwen-local",
        timeout_seconds=77.0,
        api_key="secret-token",
        http_client=transport,
        cache_prompt=False,
    )
    cloned = with_key.with_sampling(SamplingParams(temperature=0.3, seed=45))
    assert cloned.default_temperature == 0.3
    assert cloned.default_seed == 45
    assert cloned.base_url == with_key.base_url
    assert cloned.model == "qwen-local"
    assert cloned.timeout_seconds == 77.0
    assert cloned.cache_prompt is False
    assert cloned.check_health() is True
    assert transport.calls[-1]["headers"]["Authorization"] == "Bearer secret-token"
    assert "secret-token" not in transport.calls[-1]["url"]


def test_check_health_fallback_and_offline() -> None:
    def fallback_handler(method: str, url: str, *_args: Any) -> HttpResponse:
        if url.endswith("/models"):
            return HttpResponse(status_code=404, body=b"not found")
        return HttpResponse(status_code=200, body=b'{"status":"ok"}')

    t_fb = _FakeTransport(fallback_handler)
    assert LlamaServerClient(http_client=t_fb).check_health(timeout_seconds=2.5) is True
    assert [c["url"] for c in t_fb.calls] == [
        "http://127.0.0.1:8080/v1/models",
        "http://127.0.0.1:8080/health",
    ]
    assert t_fb.calls[0]["timeout"] == 2.5

    def exc_then_ok(method: str, url: str, *_args: Any) -> HttpResponse:
        if url.endswith("/models"):
            raise ConnectionError("boom")
        return _json_resp(200, {"status": "ok"})

    assert LlamaServerClient(http_client=_FakeTransport(exc_then_ok)).check_health() is True

    def always_down(*_args: Any) -> HttpResponse:
        raise OSError("refused")

    assert LlamaServerClient(http_client=_FakeTransport(always_down)).check_health() is False


def test_get_props_and_count_tokens_variants() -> None:
    responses: list[HttpResponse | Exception] = [
        _json_resp(
            200,
            {
                "default_generation_settings": {"n_ctx": 16384, "model": "fallback.gguf"},
                "total_slots": 4,
                "model_path": "/models/main.gguf",
            },
        ),
        _json_resp(200, {"n_ctx": 4096, "default_generation_settings": {"model": "top.gguf"}}),
        _json_resp(200, {"n_ctx": 0}),
        _json_resp(200, {"n_ctx": True}),
        _json_resp(200, ["not-a-dict"]),
        _json_resp(503, {"error": "loading"}),
        ConnectionError("offline"),
    ]

    def handler(*_args: Any) -> HttpResponse:
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = LlamaServerClient(http_client=_FakeTransport(handler))
    assert client.get_props() == ServerProps(n_ctx=16384, total_slots=4, model_path="/models/main.gguf")
    assert client.get_props() == ServerProps(n_ctx=4096, total_slots=1, model_path="top.gguf")
    assert client.get_props() is None
    assert client.get_props() is None
    assert client.get_props() is None
    assert client.get_props() is None
    assert client.get_props() is None

    tok_resps: list[HttpResponse | Exception] = [
        _json_resp(200, {"tokens": [1, 2, 3, 4]}),
        _json_resp(200, {"tokens": "bad"}),
        _json_resp(200, [1, 2]),
        _json_resp(500, {}),
        TimeoutError("slow"),
    ]

    def tok_handler(*_args: Any) -> HttpResponse:
        item = tok_resps.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    tok_transport = _FakeTransport(tok_handler)
    tok_client = LlamaServerClient(http_client=tok_transport)
    assert tok_client.count_tokens("hello world") == 4
    assert tok_transport.calls[0]["url"] == "http://127.0.0.1:8080/tokenize"
    assert tok_transport.calls[0]["json"] == {"content": "hello world"}
    assert tok_client.count_tokens("bad") is None
    assert tok_client.count_tokens("list") is None
    assert tok_client.count_tokens("err") is None
    assert tok_client.count_tokens("timeout") is None


def test_get_live_telemetry_full_degraded_and_offline() -> None:
    def full_handler(method: str, url: str, *_args: Any) -> HttpResponse:
        if url.endswith("/props"):
            return _json_resp(
                200,
                {"default_generation_settings": {"n_ctx": 8192}, "total_slots": 3, "model_path": "coder.gguf"},
            )
        if url.endswith("/slots"):
            return _json_resp(
                200,
                [
                    "ignore-non-dict",
                    {"id": 0, "state": "processing", "n_ctx": 8192, "n_past": 500, "tokens_per_sec": 40.0},
                    {"id": 1, "state": 0, "cache_n": 300, "timings": {"predicted_per_second": 60.0}},
                    {"id": 2, "is_processing": True, "kv_cached_tokens": 200, "tokens_per_sec": 0.0},
                ],
            )
        return _json_resp(404, {})

    full = LlamaServerClient(http_client=_FakeTransport(full_handler)).get_live_telemetry()
    assert full.online is True
    assert full.model == "coder.gguf"
    assert full.n_ctx == 8192
    assert full.total_slots == 3
    assert full.busy_slots == 2
    assert full.kv_cached_tokens == 1000
    assert full.tokens_per_sec == pytest.approx(50.0)
    assert len(full.slots) == 3

    def degraded_slots(method: str, url: str, *_args: Any) -> HttpResponse:
        if url.endswith("/props"):
            return _json_resp(200, {"n_ctx": 4096, "total_slots": 2, "model_path": "m.gguf"})
        return HttpResponse(status_code=404, body=b"disabled")

    deg = LlamaServerClient(http_client=_FakeTransport(degraded_slots)).get_live_telemetry()
    assert deg.online is True
    assert deg.n_ctx == 4096
    assert deg.total_slots == 2
    assert deg.slots == ()

    def slots_raises(method: str, url: str, *_args: Any) -> HttpResponse:
        if url.endswith("/props"):
            return _json_resp(500, {})
        if url.endswith("/slots"):
            raise RuntimeError("slots blocked")
        return HttpResponse(status_code=200, body=b"ok")

    health_only = LlamaServerClient(model="fallback", http_client=_FakeTransport(slots_raises)).get_live_telemetry()
    assert health_only.online is True
    assert health_only.model == "fallback"
    assert health_only.slots == ()

    def all_down(*_args: Any) -> HttpResponse:
        raise OSError("down")

    offline = LlamaServerClient(model="offline-m", http_client=_FakeTransport(all_down)).get_live_telemetry()
    assert offline == ServerLiveTelemetry(online=False, model="offline-m")


def test_infill_success_and_error_paths() -> None:
    transport = _FakeTransport(
        lambda *_: _json_resp(
            200,
            {
                "content": "  return x + 1\n",
                "model": "qwen-fim",
                "timings": {"prompt_n": 100, "cache_n": 80, "predicted_n": 6, "predicted_per_second": 42.5},
            },
        )
    )
    client = LlamaServerClient(http_client=transport, default_temperature=0.05)
    res = client.infill("def f(x):\n", "\n# end", max_tokens=64, stop=["\n\n"])
    assert res.ok is True
    assert res.text == "  return x + 1\n"
    assert res.model == "qwen-fim"
    assert res.input_tokens == 100
    assert res.cached_input_tokens == 80
    assert res.output_tokens == 6
    assert res.tokens_per_sec == pytest.approx(42.5)
    sent = transport.calls[0]
    assert sent["url"] == "http://127.0.0.1:8080/infill"
    assert sent["json"] == {
        "input_prefix": "def f(x):\n",
        "input_suffix": "\n# end",
        "n_predict": 64,
        "temperature": 0.05,
        "cache_prompt": True,
        "stop": ["\n\n"],
    }

    err_resps: list[HttpResponse | Exception] = [
        ConnectionError("unreachable"),
        HttpResponse(status_code=500, body=b"server error"),
        HttpResponse(status_code=200, body=b"{bad json"),
        _json_resp(200, ["not-an-object"]),
    ]
    err_client = LlamaServerClient(
        http_client=_FakeTransport(
            lambda *_: (_ for _ in ()).throw(err_resps[0])
            if isinstance(err_resps[0], Exception)
            else err_resps.pop(0)
        )
    )
    # Test exception first then pop remaining responses cleanly.
    first = err_client.infill("a", "b")
    assert first.ok is False and "unreachable" in (first.error or "")
    err_resps.pop(0)
    assert "HTTP 500" in (err_client.infill("a", "b").error or "")
    assert "Invalid JSON" in (err_client.infill("a", "b").error or "")
    assert err_client.infill("a", "b").ok is False


def test_chat_kv_cache_metrics_and_response_format_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([10.0, 10.5])
    monkeypatch.setattr(llama_mod.time, "monotonic", lambda: next(ticks))

    def handler(method: str, url: str, body: Mapping[str, Any] | None, *_args: Any) -> HttpResponse:
        if body and "response_format" in body:
            return HttpResponse(status_code=422, body=b'{"error":"grammar unsupported"}')
        return _json_resp(
            200,
            {
                "model": "qwen2.5-coder",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 50,
                    "prompt_tokens_details": {"cached_tokens": 100},
                },
                "timings": {"cache_n": 320},
            },
        )

    transport = _FakeTransport(handler)
    client = LlamaServerClient(http_client=transport, default_seed=42)
    res = client.chat(
        "Be concise.",
        "Return JSON.",
        max_tokens=200,
        response_format={"type": "json_schema"},
        stop=["DONE"],
    )
    assert res.ok is True
    assert res.text == '{"ok": true}'
    assert res.model == "qwen2.5-coder"
    assert res.input_tokens == 500
    assert res.cached_input_tokens == 320  # timings.cache_n preferred
    assert res.output_tokens == 50
    assert res.latency_ms == 500
    assert res.tokens_per_sec == pytest.approx(100.0)  # 50 / 0.5s fallback

    assert len(transport.calls) == 2
    assert transport.calls[0]["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert transport.calls[0]["json"]["cache_prompt"] is True
    assert transport.calls[0]["json"]["seed"] == 42
    assert transport.calls[0]["json"]["stop"] == ["DONE"]
    assert "response_format" in transport.calls[0]["json"]
    assert "response_format" not in transport.calls[1]["json"]


def test_chat_details_cache_fallback_single_retry_and_errors() -> None:
    transport_details = _FakeTransport(
        lambda *_: _json_resp(
            200,
            {
                "choices": [{"message": {"content": "hi"}}],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 10,
                    "prompt_tokens_details": {"cached_tokens": 90},
                },
                "timings": {"cache_n": 0, "predicted_per_second": 33.3},
            },
        )
    )
    res = LlamaServerClient(http_client=transport_details).chat("", "ping", stop="ignored")
    assert res.ok is True
    assert res.cached_input_tokens == 90
    assert res.tokens_per_sec == pytest.approx(33.3)
    assert transport_details.calls[0]["json"]["messages"] == [{"role": "user", "content": "ping"}]
    assert "stop" not in transport_details.calls[0]["json"]

    # Retry stops after exactly 1 retry when 400 persists.
    t_400 = _FakeTransport(lambda *_: HttpResponse(status_code=400, body=b"bad request"))
    r_400 = LlamaServerClient(http_client=t_400).chat(
        "s", "u", response_format={"type": "json_object"}
    )
    assert r_400.ok is False and "HTTP 400" in (r_400.error or "")
    assert len(t_400.calls) == 2

    # Non-400/422 errors do NOT retry.
    t_500 = _FakeTransport(lambda *_: HttpResponse(status_code=500, body=b"oops"))
    assert LlamaServerClient(http_client=t_500).chat("s", "u", response_format={"type": "json_object"}).ok is False
    assert len(t_500.calls) == 1

    # Network, invalid JSON, and non-mapping JSON never raise.
    t_net = _FakeTransport(lambda *_: (_ for _ in ()).throw(TimeoutError("timed out")))
    r_net = LlamaServerClient(http_client=t_net).chat("s", "u")
    assert r_net.ok is False and "timed out" in (r_net.error or "")

    t_bad_json = _FakeTransport(lambda *_: HttpResponse(status_code=200, body=b"not-json"))
    assert "Invalid JSON" in (LlamaServerClient(http_client=t_bad_json).chat("s", "u").error or "")

    t_list = _FakeTransport(lambda *_: _json_resp(200, ["oops"]))
    assert LlamaServerClient(http_client=t_list).chat("s", "u").ok is False


def test_duck_typed_httpx_shaped_client_transport() -> None:
    duck = _FakeDuckClient(
        get_fn=lambda url: _FakeDuckResponse(
            200,
            text=json.dumps({"n_ctx": 2048, "total_slots": 1}),
            headers={"X-Test": "ok"},
        )
        if url.endswith("/props")
        else _FakeDuckResponse(200, content=b'{"status":"ok"}'),
        post_fn=lambda url, payload: _FakeDuckResponse(
            200,
            content=json.dumps({"choices": [{"message": {"content": "duck-ok"}}]}).encode("utf-8"),
        ),
    )
    assert not isinstance(duck, HttpTransport)
    client = LlamaServerClient(http_client=duck, api_key="k-duck")
    assert client.get_props() == ServerProps(n_ctx=2048, total_slots=1, model_path="")
    assert client.check_health() is True
    res = client.chat("sys", "hi")
    assert res.ok is True and res.text == "duck-ok"
    assert duck.calls[-1]["headers"]["Authorization"] == "Bearer k-duck"

    # Unsupported method raises ValueError in _DuckClientTransport directly.
    duck_adapter = llama_mod._DuckClientTransport(duck)
    with pytest.raises(ValueError, match="Unsupported HTTP method"):
        duck_adapter.request("DELETE", "http://127.0.0.1:8080/x")

    # Exceptions from non-stdlib client are caught cleanly.
    broken_duck = _FakeDuckClient(
        post_fn=lambda *_: (_ for _ in ()).throw(RuntimeError("httpx ConnectError"))
    )
    res_err = LlamaServerClient(http_client=broken_duck).chat("sys", "hi")
    assert res_err.ok is False and "ConnectError" in (res_err.error or "")


def test_default_stdlib_urllib_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    attempt = 0

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0.0) -> _FakeUrllibResp:
        nonlocal attempt
        attempt += 1
        calls.append(
            {
                "method": req.get_method(),
                "url": req.full_url,
                "timeout": timeout,
                "headers": dict(req.header_items()),
                "data": json.loads(req.data.decode("utf-8")) if req.data else None,
            }
        )
        if req.full_url.endswith("/chat/completions") and attempt == 2:
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                Message(),
                io.BytesIO(b'{"error":"bad format"}'),
            )
        if req.full_url.endswith("/chat/completions"):
            return _FakeUrllibResp(
                200,
                json.dumps({"choices": [{"message": {"content": "urllib-ok"}}]}).encode("utf-8"),
                headers={"X-Engine": "llama"},
            )
        if req.full_url.endswith("/models"):
            return _FakeUrllibResp(200, b'{"data": []}')
        raise urllib.error.URLError("unexpected")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = LlamaServerClient(base_url="http://127.0.0.1:8080/v1")
    assert client.check_health(timeout_seconds=1.5) is True
    res = client.chat("sys", "hello", response_format={"type": "json_object"})
    assert res.ok is True and res.text == "urllib-ok"
    assert len(calls) == 3
    assert calls[0]["method"] == "GET"
    assert calls[1]["headers"]["Content-type"] == "application/json"
    assert "response_format" in calls[1]["data"]
    assert "response_format" not in calls[2]["data"]

    def raise_url_err(req: urllib.request.Request, timeout: float = 0.0) -> Any:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", raise_url_err)
    assert client.chat("sys", "hello").ok is False


def test_helper_edge_cases() -> None:
    assert llama_mod._derive_origin("localhost:8080/v1/") == "localhost:8080"
    assert llama_mod._to_int("not-an-int") is None
    assert llama_mod._to_int(False) is None
    assert llama_mod._to_float("not-a-float") is None
    assert llama_mod._to_float(True) is None
