"""Offline unit tests for agentkit.budget.providers.cloudflare."""

from __future__ import annotations

import json
import urllib.request
from email.message import Message
from typing import Any, Self

import pytest

from agentkit.budget import AccountProfile, CallSpec
from agentkit.budget.providers import (
    CF_GATEWAY_COMPAT_SCHEME,
    CF_GATEWAY_HOST,
    DEFAULT_CF_PROVIDER_SLUGS,
    CloudflareGatewayConfig,
    OpenAICompatibleRESTProvider,
    cf_gateway_headers_for_url,
    is_cf_gateway_url,
    make_cf_gateway_opener,
    resolve_cf_gateway_url,
)


class _FakeHTTPResponse:
    def __init__(self, body: dict[str, Any]) -> None:
        self._payload = json.dumps(body).encode("utf-8")
        self.headers = Message()

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


def test_config_validation_and_urls() -> None:
    assert CF_GATEWAY_HOST == "gateway.ai.cloudflare.com"
    assert CF_GATEWAY_COMPAT_SCHEME == "cf-gateway://compat"
    assert DEFAULT_CF_PROVIDER_SLUGS["gemini"] == "google-ai-studio/v1beta"

    cfg = CloudflareGatewayConfig(
        account_id="acct_123-ABC",
        gateway_name="prod-gateway_01",
        token="  cf-secret-token  ",
    )
    assert cfg.base_prefix == "https://gateway.ai.cloudflare.com/v1/acct_123-ABC/prod-gateway_01"
    assert cfg.compat_url == (
        "https://gateway.ai.cloudflare.com/v1/acct_123-ABC/prod-gateway_01/compat"
    )
    assert cfg.transparent_proxy is False

    bad_segments = [
        "",
        "   ",
        "../etc",
        "acct/sub",
        "has space",
        "a" * 65,
        "acct\n",
        "acct?x=1",
    ]
    for bad in bad_segments:
        with pytest.raises(ValueError, match="account_id"):
            CloudflareGatewayConfig(account_id=bad, gateway_name="valid")
        with pytest.raises(ValueError, match="gateway_name"):
            CloudflareGatewayConfig(account_id="valid", gateway_name=bad)


def test_is_cf_gateway_url_anti_spoofing() -> None:
    assert is_cf_gateway_url("https://gateway.ai.cloudflare.com/v1/a/g/openai") is True
    assert is_cf_gateway_url("  https://GATEWAY.AI.CLOUDFLARE.COM/v1/a/g/compat  ") is True
    assert is_cf_gateway_url("https://gateway.ai.cloudflare.com:443/v1/a/g") is True

    spoofed = [
        "https://gateway.ai.cloudflare.com.evil.com/v1/a/g",
        "https://evil-gateway.ai.cloudflare.com/v1/a/g",
        "https://api.openai.com/v1/chat/completions",
        "http://127.0.0.1:8080/v1/chat/completions",
        "https://evil.com/@gateway.ai.cloudflare.com",
        "",
        "not-a-url",
        "https://[::1",
    ]
    for url in spoofed:
        assert is_cf_gateway_url(url) is False


def test_resolve_cf_gateway_url_slugs_custom_paths_and_rejections() -> None:
    cfg = CloudflareGatewayConfig(account_id="acct1", gateway_name="gw1")

    assert (
        resolve_cf_gateway_url(cfg, "openai")
        == "https://gateway.ai.cloudflare.com/v1/acct1/gw1/openai"
    )
    assert (
        resolve_cf_gateway_url(cfg, "  GEMINI_OPENAI ")
        == "https://gateway.ai.cloudflare.com/v1/acct1/gw1/google-ai-studio/v1beta/openai"
    )
    assert (
        resolve_cf_gateway_url(cfg, "openrouter")
        == "https://gateway.ai.cloudflare.com/v1/acct1/gw1/openrouter/v1"
    )
    assert (
        resolve_cf_gateway_url(cfg, "workers-ai/v1")
        == "https://gateway.ai.cloudflare.com/v1/acct1/gw1/workers-ai/v1"
    )

    invalid_slugs = [
        "",
        "   ",
        "../secret",
        "openai/../secret",
        "./openai",
        "/openai",
        "openai/",
        "openai//v1",
        "https://evil.com/openai",
        "openai v1",
        "openai?token=1",
        "openai#frag",
        r"openai\v1",
    ]
    for bad in invalid_slugs:
        with pytest.raises(ValueError):
            resolve_cf_gateway_url(cfg, bad)


def test_cf_gateway_headers_for_url() -> None:
    cfg = CloudflareGatewayConfig(account_id="acct1", gateway_name="gw1", token="  tok-123  ")
    empty_tok_cfg = CloudflareGatewayConfig(account_id="acct1", gateway_name="gw1", token="   ")

    cf_url = resolve_cf_gateway_url(cfg, "openai")
    assert cf_gateway_headers_for_url(cf_url, cfg) == {
        "cf-aig-authorization": "Bearer tok-123"
    }
    assert cf_gateway_headers_for_url(cf_url, None) == {}
    assert cf_gateway_headers_for_url(cf_url, empty_tok_cfg) == {}
    assert cf_gateway_headers_for_url("https://api.openai.com/v1/chat/completions", cfg) == {}
    assert cf_gateway_headers_for_url("https://gateway.ai.cloudflare.com.evil.com/v1", cfg) == {}


def test_make_cf_gateway_opener_unredirected_header_only_on_cf_host() -> None:
    seen_requests: list[urllib.request.Request] = []

    def fake_transport(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        seen_requests.append(req)
        return _FakeHTTPResponse({"ok": True})

    opener = make_cf_gateway_opener("  cf-tok-999  ", transport=fake_transport)

    cf_req = urllib.request.Request(
        "https://gateway.ai.cloudflare.com/v1/acct1/gw1/openai/chat/completions",
        method="POST",
    )
    opener(cf_req, timeout=5.0)
    assert cf_req.unredirected_hdrs.get("Cf-aig-authorization") == "Bearer cf-tok-999"
    assert "Cf-aig-authorization" not in cf_req.headers

    for non_cf_url in (
        "https://api.openai.com/v1/chat/completions",
        "http://127.0.0.1:8080/v1/chat/completions",
        "https://gateway.ai.cloudflare.com.evil.com/v1/acct1/gw1/openai",
    ):
        other_req = urllib.request.Request(non_cf_url, method="POST")
        opener(other_req, timeout=5.0)
        assert "Cf-aig-authorization" not in other_req.unredirected_hdrs
        assert "Cf-aig-authorization" not in other_req.headers

    blank_opener = make_cf_gateway_opener("   ", transport=fake_transport)
    cf_req_no_tok = urllib.request.Request(
        "https://gateway.ai.cloudflare.com/v1/acct1/gw1/openai/chat/completions",
        method="POST",
    )
    blank_opener(cf_req_no_tok, timeout=5.0)
    assert "Cf-aig-authorization" not in cf_req_no_tok.unredirected_hdrs

    assert len(seen_requests) == 5


def test_openai_compat_provider_integration_with_cf_gateway_opener() -> None:
    cfg = CloudflareGatewayConfig(account_id="acct1", gateway_name="gw1", token="cf-tok-xyz")
    captured: dict[str, Any] = {}

    def fake_transport(req: urllib.request.Request, timeout: float = 0.0) -> _FakeHTTPResponse:
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["cf_auth"] = req.unredirected_hdrs.get("Cf-aig-authorization")
        return _FakeHTTPResponse(
            {
                "choices": [{"message": {"content": "hello from gateway"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            }
        )

    provider = OpenAICompatibleRESTProvider(
        base_url=resolve_cf_gateway_url(cfg, "openai"),
        api_key="sk-upstream",
        opener=make_cf_gateway_opener(cfg.token, transport=fake_transport),
    )
    profile = AccountProfile(
        profile_id="cf-oai",
        provider="openai",
        account_id="acct1",
        model="gpt-4o-mini",
        tier="paid",
    )
    resp = provider.invoke(profile, CallSpec(task_type="chat", prompt_text="Hi"))
    assert resp.text == "hello from gateway"
    assert (
        captured["url"]
        == "https://gateway.ai.cloudflare.com/v1/acct1/gw1/openai/chat/completions"
    )
    assert captured["auth"] == "Bearer sk-upstream"
    assert captured["cf_auth"] == "Bearer cf-tok-xyz"
