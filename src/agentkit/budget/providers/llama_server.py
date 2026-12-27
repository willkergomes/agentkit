"""Zero-dependency stdlib client for local llama-server (llama.cpp) HTTP APIs."""

from __future__ import annotations

import inspect
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..retry import SamplingParams

DEFAULT_LLAMA_BASE_URL = "http://127.0.0.1:8080/v1"
DEFAULT_UNATTENDED_TIMEOUT_SECONDS = 180.0
DEFAULT_UNATTENDED_MAX_TOKENS = 1536

__all__ = [
    "DEFAULT_LLAMA_BASE_URL", "DEFAULT_UNATTENDED_MAX_TOKENS",
    "DEFAULT_UNATTENDED_TIMEOUT_SECONDS", "HttpResponse", "HttpTransport",
    "LlamaServerClient", "LlmInvocationResult", "ServerLiveTelemetry",
    "ServerProps", "SlotTelemetry",
]


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response envelope returned by :class:`HttpTransport`."""

    status_code: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


@runtime_checkable
class HttpTransport(Protocol):
    """Duck-typed HTTP transport protocol avoiding mandatory third-party deps."""

    def request(
        self, method: str, url: str, *, json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None, timeout: float = 30.0,
    ) -> HttpResponse: ...


@dataclass(frozen=True)
class ServerProps:
    """Static runtime properties parsed from ``GET /props``."""

    n_ctx: int
    total_slots: int = 1
    model_path: str = ""


@dataclass(frozen=True)
class SlotTelemetry:
    """Per-slot live state parsed from ``GET /slots``."""

    slot_id: int
    state: str
    n_ctx: int
    kv_cached_tokens: int
    tokens_per_sec: float | None = None


@dataclass(frozen=True)
class ServerLiveTelemetry:
    """Aggregated health, slot occupancy, KV cache, and throughput snapshot."""

    online: bool
    model: str = ""
    n_ctx: int = 0
    total_slots: int = 0
    busy_slots: int = 0
    kv_cached_tokens: int = 0
    tokens_per_sec: float | None = None
    slots: tuple[SlotTelemetry, ...] = ()


@dataclass(frozen=True)
class LlmInvocationResult:
    """Normalized result for ``chat()`` and ``infill()`` (never raises on failure)."""

    ok: bool
    text: str
    model: str
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    tokens_per_sec: float | None = None
    latency_ms: int = 0
    error: str | None = None


def _headers_map(raw: Any) -> dict[str, str]:
    return {str(k): str(v) for k, v in raw.items()} if raw is not None and hasattr(raw, "items") else {}


def _as_map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _num(value: Any, kind: type[int | float]) -> Any:
    if value is None or isinstance(value, bool):
        return None
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    return _num(value, int)  # type: ignore[no-any-return]


def _to_float(value: Any) -> float | None:
    return _num(value, float)  # type: ignore[no-any-return]


def _derive_origin(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    p = urllib.parse.urlsplit(cleaned)
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else cleaned.removesuffix("/v1")


def _normalize_stop(stop: Sequence[str] | None) -> list[str] | None:
    if stop is not None and isinstance(stop, Sequence) and not isinstance(stop, (str, bytes)):
        return [str(s) for s in stop] or None
    return None


def _resolve_tps(timings: Mapping[str, Any], out_tok: int, latency_ms: int) -> float | None:
    tps = _to_float(timings.get("predicted_per_second"))
    if (tps is None or tps <= 0.0) and out_tok > 0 and latency_ms > 0:
        return out_tok / (latency_ms / 1000.0)
    return tps if tps is not None and tps > 0.0 else None


def _is_native_transport(client: Any) -> bool:
    req = getattr(client, "request", None)
    if not callable(req):
        return False
    try:
        return "json_body" in inspect.signature(req).parameters
    except (TypeError, ValueError):
        return False


class _UrllibTransport:
    """Default stdlib ``urllib.request`` implementation of :class:`HttpTransport`."""

    def request(
        self, method: str, url: str, *, json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None, timeout: float = 30.0,
    ) -> HttpResponse:
        req_headers, data = dict(headers or {}), None
        if json_body is not None:
            data = json.dumps(dict(json_body)).encode("utf-8")
            if not any(k.lower() == "content-type" for k in req_headers):
                req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", None) or resp.getcode() or 200)
                return HttpResponse(status, resp.read(), _headers_map(getattr(resp, "headers", None)))
        except urllib.error.HTTPError as exc:
            body = exc.read() if hasattr(exc, "read") else b""
            hdrs = _headers_map(getattr(exc, "headers", None))
            if hasattr(exc, "close"):
                exc.close()
            return HttpResponse(int(exc.code), body, hdrs)


class _DuckClientTransport:
    """Adapter wrapping duck-typed ``httpx.Client``-style objects (``.get`` / ``.post``)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def request(
        self, method: str, url: str, *, json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None, timeout: float = 30.0,
    ) -> HttpResponse:
        verb, req_headers = method.upper(), dict(headers or {})
        if verb == "GET":
            raw_resp = self._client.get(url, headers=req_headers, timeout=timeout)
        elif verb == "POST":
            payload = dict(json_body) if json_body is not None else None
            raw_resp = self._client.post(url, json=payload, headers=req_headers, timeout=timeout)
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")
        raw_content = getattr(raw_resp, "content", None)
        body = bytes(raw_content) if isinstance(raw_content, (bytes, bytearray)) else str(getattr(raw_resp, "text", "")).encode("utf-8")
        return HttpResponse(int(raw_resp.status_code), body, _headers_map(getattr(raw_resp, "headers", None)))


def _parse_slot(
    idx: int, item: Mapping[str, Any], default_n_ctx: int
) -> tuple[SlotTelemetry, bool]:
    raw_state, is_proc = item.get("state"), bool(item.get("is_processing"))
    if isinstance(raw_state, str) and raw_state.strip():
        state = raw_state.strip().lower()
        busy = state not in ("idle", "free", "0")
    elif isinstance(raw_state, int) and not isinstance(raw_state, bool):
        busy = raw_state != 0 or is_proc
        state = "processing" if busy else "idle"
    else:
        busy, state = is_proc, ("processing" if is_proc else "idle")
    n_ctx = _to_int(item.get("n_ctx"))
    keys = (item.get("kv_cached_tokens"), item.get("cache_n"), item.get("n_past"))
    raw_cache = next((v for v in keys if v is not None), None)
    tps = _to_float(item.get("tokens_per_sec"))
    if tps is None:
        tps = _to_float(_as_map(item.get("timings")).get("predicted_per_second"))
    slot_id = _to_int(item.get("id"))
    return SlotTelemetry(
        slot_id=slot_id if slot_id is not None else idx, state=state,
        n_ctx=max(0, n_ctx if n_ctx is not None else default_n_ctx),
        kv_cached_tokens=max(0, _to_int(raw_cache) or 0),
        tokens_per_sec=tps if tps is not None and tps > 0.0 else None,
    ), busy


def _parse_chat_result(
    data: Mapping[str, Any], *, default_model: str, latency_ms: int
) -> LlmInvocationResult:
    choices = data.get("choices")
    msg = _as_map(_as_map(choices[0] if isinstance(choices, list) and choices else None).get("message"))
    usage, timings = _as_map(data.get("usage")), _as_map(data.get("timings"))
    details = _as_map(usage.get("prompt_tokens_details"))
    t_cache, d_cache = _to_int(timings.get("cache_n")), _to_int(details.get("cached_tokens"))
    cached = max(0, (t_cache if t_cache is not None and t_cache > 0 else d_cache) or 0)
    out_tok = max(0, _to_int(usage.get("completion_tokens")) or 0)
    return LlmInvocationResult(
        ok=True, text=str(msg["content"]) if msg.get("content") is not None else "",
        model=str(data.get("model") or default_model),
        input_tokens=max(0, _to_int(usage.get("prompt_tokens")) or 0),
        cached_input_tokens=cached, output_tokens=out_tok,
        tokens_per_sec=_resolve_tps(timings, out_tok, latency_ms), latency_ms=latency_ms,
    )


class LlamaServerClient:
    """Stdlib-first client for ``llama-server`` health, telemetry, infill, and chat APIs."""

    def __init__(
        self, *, base_url: str = DEFAULT_LLAMA_BASE_URL, model: str = "local-model",
        timeout_seconds: float = DEFAULT_UNATTENDED_TIMEOUT_SECONDS,
        api_key: str | None = None, http_client: Any | None = None,
        default_temperature: float = 0.1, default_seed: int | None = None,
        cache_prompt: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.origin = _derive_origin(self.base_url)
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._api_key = api_key
        self._http_client = http_client
        self._transport: HttpTransport = (
            _UrllibTransport() if http_client is None
            else (http_client if _is_native_transport(http_client)
                  else _DuckClientTransport(http_client))
        )
        self.default_temperature = default_temperature
        self.default_seed = default_seed
        self.cache_prompt = cache_prompt

    def _headers(self, *, json_content: bool = False) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"} if json_content else {}
        if self._api_key and self._api_key.strip():
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _redact_secret(self, message: str) -> str:
        if self._api_key and self._api_key.strip():
            message = message.replace(self._api_key, "[REDACTED]")
            key = self._api_key.strip()
            if key != self._api_key:
                message = message.replace(key, "[REDACTED]")
        return message

    def _fail(self, latency_ms: int, error: str) -> LlmInvocationResult:
        return LlmInvocationResult(
            False, "", self.model, latency_ms=latency_ms, error=self._redact_secret(error)
        )

    def _safe_request(
        self, method: str, url: str, *, json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str], timeout: float,
    ) -> HttpResponse:
        try:
            return self._transport.request(
                method, url, json_body=json_body, headers=headers, timeout=timeout
            )
        except Exception as exc:
            msg = str(exc).strip()
            cls_name = exc.__class__.__name__
            detail = f"{cls_name}: {msg}" if msg and not msg.startswith(cls_name) else (msg or cls_name)
            raise OSError(detail) from exc

    def _get_json(self, url: str, timeout: float) -> Any:
        try:
            resp = self._safe_request("GET", url, headers=self._headers(), timeout=timeout)
            return resp.json() if 200 <= resp.status_code < 300 else None
        except (OSError, ValueError, TypeError, UnicodeDecodeError):
            return None

    def _post_json(
        self, url: str, payload: dict[str, Any], timeout: float, *, fallback_format: bool = False
    ) -> tuple[Mapping[str, Any] | None, int, str | None]:
        headers, t0, retried = self._headers(json_content=True), time.monotonic(), False
        while True:
            try:
                resp = self._safe_request(
                    "POST", url, json_body=payload, headers=headers, timeout=timeout
                )
            except OSError as exc:
                return None, int((time.monotonic() - t0) * 1000), str(exc) or exc.__class__.__name__
            if (fallback_format and not retried and "response_format" in payload
                    and resp.status_code in (400, 422)):
                payload = {k: v for k, v in payload.items() if k != "response_format"}
                retried = True
                continue
            break
        latency_ms = int((time.monotonic() - t0) * 1000)
        if not (200 <= resp.status_code < 300):
            return None, latency_ms, f"HTTP {resp.status_code}: {resp.body.decode('utf-8', errors='replace').strip()[:300]}"
        try:
            data = resp.json()
        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            return None, latency_ms, f"Invalid JSON response: {exc}"
        return (data, latency_ms, None) if isinstance(data, Mapping) else (None, latency_ms, "Invalid JSON response object")

    def with_sampling(self, params: SamplingParams) -> LlamaServerClient:
        """Return a lightweight clone with ``params`` while sharing transport and config."""
        return LlamaServerClient(
            base_url=self.base_url, model=self.model, timeout_seconds=self.timeout_seconds,
            api_key=self._api_key, http_client=self._http_client,
            default_temperature=params.temperature, default_seed=params.seed,
            cache_prompt=self.cache_prompt,
        )

    def check_health(self, *, timeout_seconds: float = 5.0) -> bool:
        """Return True if ``{base_url}/models`` or ``{origin}/health`` responds 2xx."""
        headers = self._headers()
        for url in (f"{self.base_url}/models", f"{self.origin}/health"):
            try:
                resp = self._safe_request("GET", url, headers=headers, timeout=timeout_seconds)
            except OSError:
                continue
            if 200 <= resp.status_code < 300:
                return True
        return False

    def get_props(self, *, timeout_seconds: float = 3.0) -> ServerProps | None:
        """Fetch ``{origin}/props``; return None on error or invalid/non-positive ``n_ctx``."""
        data = self._get_json(f"{self.origin}/props", timeout_seconds)
        if not isinstance(data, Mapping):
            return None
        settings = _as_map(data.get("default_generation_settings"))
        n_ctx = _to_int(settings.get("n_ctx"))
        n_ctx = _to_int(data.get("n_ctx")) if n_ctx is None else n_ctx
        if n_ctx is None or n_ctx <= 0:
            return None
        slots = _to_int(data.get("total_slots"))
        return ServerProps(n_ctx, max(1, slots) if slots is not None else 1, str(data.get("model_path") or settings.get("model") or ""))

    def count_tokens(self, text: str, *, timeout_seconds: float = 5.0) -> int | None:
        """Tokenize text via ``POST {origin}/tokenize``; return token count or None on error."""
        data, _, err = self._post_json(f"{self.origin}/tokenize", {"content": text}, timeout_seconds)
        tokens = data.get("tokens") if err is None and data is not None else None
        return len(tokens) if isinstance(tokens, list) else None

    def get_live_telemetry(self, *, timeout_seconds: float = 2.0) -> ServerLiveTelemetry:
        """Aggregate ``/props`` and ``/slots`` telemetry, degrading safely on partial failure."""
        props = self.get_props(timeout_seconds=timeout_seconds)
        raw_slots = self._get_json(f"{self.origin}/slots", timeout_seconds)
        parsed_slots: list[SlotTelemetry] = []
        busy_slots, slots_ok = 0, isinstance(raw_slots, list)
        if slots_ok:
            for idx, item in enumerate(raw_slots):
                if isinstance(item, Mapping):
                    slot, is_busy = _parse_slot(idx, item, props.n_ctx if props else 0)
                    parsed_slots.append(slot)
                    busy_slots += int(is_busy)
        if not (props is not None or slots_ok or self.check_health(timeout_seconds=timeout_seconds)):
            return ServerLiveTelemetry(online=False, model=self.model)
        speeds = [s.tokens_per_sec for s in parsed_slots if s.tokens_per_sec is not None]
        n_ctx = props.n_ctx if props is not None else max((s.n_ctx for s in parsed_slots), default=0)
        return ServerLiveTelemetry(
            online=True, model=(props.model_path if props and props.model_path else self.model),
            n_ctx=n_ctx, total_slots=props.total_slots if props is not None else len(parsed_slots),
            busy_slots=busy_slots, kv_cached_tokens=sum(s.kv_cached_tokens for s in parsed_slots),
            tokens_per_sec=(sum(speeds) / len(speeds)) if speeds else None,
            slots=tuple(parsed_slots),
        )

    def infill(
        self, prefix: str, suffix: str, *, max_tokens: int = 256, temperature: float | None = None,
        stop: Sequence[str] | None = None, timeout_seconds: float | None = None,
    ) -> LlmInvocationResult:
        """Invoke ``POST {origin}/infill`` for fill-in-the-middle completion without raising."""
        payload: dict[str, Any] = {
            "input_prefix": prefix, "input_suffix": suffix, "n_predict": int(max_tokens),
            "temperature": self.default_temperature if temperature is None else float(temperature),
            "cache_prompt": True,
        }
        if (stop_list := _normalize_stop(stop)) is not None:
            payload["stop"] = stop_list
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        data, latency_ms, err = self._post_json(f"{self.origin}/infill", payload, timeout)
        if err is not None or data is None:
            return self._fail(latency_ms, err or "Unknown error")
        timings = _as_map(data.get("timings"))
        in_tok = max(0, _to_int(timings.get("prompt_n")) or _to_int(data.get("tokens_evaluated")) or 0)
        out_tok = max(0, _to_int(timings.get("predicted_n")) or _to_int(data.get("tokens_predicted")) or 0)
        return LlmInvocationResult(
            ok=True, text=str(data.get("content") or ""), model=str(data.get("model") or self.model),
            input_tokens=in_tok, cached_input_tokens=max(0, _to_int(timings.get("cache_n")) or 0),
            output_tokens=out_tok, tokens_per_sec=_resolve_tps(timings, out_tok, latency_ms),
            latency_ms=latency_ms,
        )

    def chat(
        self, system_prompt: str, user_prompt: str, *,
        max_tokens: int = DEFAULT_UNATTENDED_MAX_TOKENS, timeout_seconds: float | None = None,
        temperature: float | None = None, cache_prompt: bool | None = None,
        response_format: Mapping[str, Any] | None = None, seed: int | None = None,
        stop: Sequence[str] | None = None,
    ) -> LlmInvocationResult:
        """Invoke ``POST {base_url}/chat/completions`` with single 400/422 format fallback."""
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": "user", "content": user_prompt}
        ]
        eff_seed = self.default_seed if seed is None else seed
        payload: dict[str, Any] = {
            "model": self.model, "messages": messages, "max_tokens": int(max_tokens),
            "temperature": self.default_temperature if temperature is None else float(temperature),
            "cache_prompt": self.cache_prompt if cache_prompt is None else bool(cache_prompt),
        }
        if eff_seed is not None:
            payload["seed"] = int(eff_seed)
        if (stop_list := _normalize_stop(stop)) is not None:
            payload["stop"] = stop_list
        if response_format is not None:
            payload["response_format"] = dict(response_format)
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        data, latency_ms, err = self._post_json(
            f"{self.base_url}/chat/completions", payload, timeout, fallback_format=True
        )
        if err is not None or data is None:
            return self._fail(latency_ms, err or "Unknown error")
        return _parse_chat_result(data, default_model=self.model, latency_ms=latency_ms)
