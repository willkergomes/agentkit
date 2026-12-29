"""Stdlib-only Cloudflare AI Gateway URL/header builders and anti-SSRF opener."""

from __future__ import annotations

import re
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlparse

CF_GATEWAY_HOST = "gateway.ai.cloudflare.com"
CF_GATEWAY_COMPAT_SCHEME = "cf-gateway://compat"

DEFAULT_CF_PROVIDER_SLUGS: Mapping[str, str] = MappingProxyType(
    {
        "gemini": "google-ai-studio/v1beta",
        "gemini_openai": "google-ai-studio/v1beta/openai",
        "groq": "groq",
        "openrouter": "openrouter/v1",
        "openai": "openai",
    }
)

_ID_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class CloudflareGatewayConfig:
    """Validated Cloudflare AI Gateway target and optional gateway token."""

    account_id: str
    gateway_name: str
    token: str = ""
    transparent_proxy: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.account_id, str) or _ID_SEGMENT_RE.fullmatch(self.account_id) is None:
            raise ValueError(
                f"account_id {self.account_id!r} must match {_ID_SEGMENT_RE.pattern}"
            )
        if (
            not isinstance(self.gateway_name, str)
            or _ID_SEGMENT_RE.fullmatch(self.gateway_name) is None
        ):
            raise ValueError(
                f"gateway_name {self.gateway_name!r} must match {_ID_SEGMENT_RE.pattern}"
            )

    @property
    def base_prefix(self) -> str:
        """Return the base HTTPS URL prefix for this gateway."""
        return f"https://{CF_GATEWAY_HOST}/v1/{self.account_id}/{self.gateway_name}"

    @property
    def compat_url(self) -> str:
        """Return the OpenAI-compatible Cloudflare AI Gateway endpoint base URL."""
        return f"{self.base_prefix}/compat"


def is_cf_gateway_url(url: str) -> bool:
    """Return True iff the URL hostname strictly matches Cloudflare AI Gateway."""
    try:
        hostname = urlparse(url.strip()).hostname
    except ValueError:
        return False
    return (hostname or "").strip().lower() == CF_GATEWAY_HOST


def resolve_cf_gateway_url(config: CloudflareGatewayConfig, provider_slug: str) -> str:
    """Resolve a known provider alias or safe relative path onto the gateway prefix."""
    cleaned = provider_slug.strip()
    if not cleaned:
        raise ValueError("provider_slug must be a non-empty string")
    mapped = DEFAULT_CF_PROVIDER_SLUGS.get(cleaned.lower())
    if mapped is not None:
        resolved = mapped
    else:
        if (
            "://" in cleaned
            or cleaned.startswith("/")
            or ".." in cleaned
            or any(ch.isspace() for ch in cleaned)
        ):
            raise ValueError(f"Invalid Cloudflare provider slug or path: {provider_slug!r}")
        segments = cleaned.split("/")
        if any(seg == "." or _PATH_SEGMENT_RE.fullmatch(seg) is None for seg in segments):
            raise ValueError(f"Invalid Cloudflare provider slug or path: {provider_slug!r}")
        resolved = cleaned
    return f"{config.base_prefix}/{resolved}"


def cf_gateway_headers_for_url(
    url: str,
    config: CloudflareGatewayConfig | None,
) -> dict[str, str]:
    """Return gateway auth header only when config has a token and url targets CF Gateway."""
    if config is None:
        return {}
    clean_token = config.token.strip()
    if not clean_token or not is_cf_gateway_url(url):
        return {}
    return {"cf-aig-authorization": f"Bearer {clean_token}"}


def make_cf_gateway_opener(
    token: str,
    *,
    transport: Callable[..., Any] | None = None,
) -> Callable[..., Any]:
    """Build a urllib-compatible opener attaching unredirected gateway auth only to CF hosts."""
    clean_token = token.strip()
    base_opener = transport if transport is not None else urllib.request.urlopen

    def _opener(req: Any, *args: Any, **kwargs: Any) -> Any:
        if (
            clean_token
            and isinstance(req, urllib.request.Request)
            and is_cf_gateway_url(req.full_url)
        ):
            req.add_unredirected_header("cf-aig-authorization", f"Bearer {clean_token}")
        return base_opener(req, *args, **kwargs)

    return _opener
