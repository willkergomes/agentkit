"""Stdlib-only provider adapters for agentkit.budget."""

from .cloudflare import (
    CF_GATEWAY_COMPAT_SCHEME,
    CF_GATEWAY_HOST,
    DEFAULT_CF_PROVIDER_SLUGS,
    CloudflareGatewayConfig,
    cf_gateway_headers_for_url,
    is_cf_gateway_url,
    make_cf_gateway_opener,
    resolve_cf_gateway_url,
)
from .gemini_rest import GeminiRESTProvider, classify_gemini_error, parse_rate_limit_headers
from .llama_server import (
    DEFAULT_LLAMA_BASE_URL,
    DEFAULT_UNATTENDED_MAX_TOKENS,
    DEFAULT_UNATTENDED_TIMEOUT_SECONDS,
    HttpResponse,
    HttpTransport,
    LlamaServerClient,
    LlmInvocationResult,
    ServerLiveTelemetry,
    ServerProps,
    SlotTelemetry,
)
from .openai_compat_rest import OpenAICompatibleRESTProvider, classify_openai_error

__all__ = [
    "CF_GATEWAY_COMPAT_SCHEME",
    "CF_GATEWAY_HOST",
    "DEFAULT_CF_PROVIDER_SLUGS",
    "DEFAULT_LLAMA_BASE_URL",
    "DEFAULT_UNATTENDED_MAX_TOKENS",
    "DEFAULT_UNATTENDED_TIMEOUT_SECONDS",
    "CloudflareGatewayConfig",
    "GeminiRESTProvider",
    "HttpResponse",
    "HttpTransport",
    "LlamaServerClient",
    "LlmInvocationResult",
    "OpenAICompatibleRESTProvider",
    "ServerLiveTelemetry",
    "ServerProps",
    "SlotTelemetry",
    "cf_gateway_headers_for_url",
    "classify_gemini_error",
    "classify_openai_error",
    "is_cf_gateway_url",
    "make_cf_gateway_opener",
    "parse_rate_limit_headers",
    "resolve_cf_gateway_url",
]
