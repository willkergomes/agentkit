"""Pre-flight text, multimodal, cache-discount, and calibrated token estimator."""

from __future__ import annotations

import math
from typing import Any

from .models import (
    AccountProfile,
    CalibrationStats,
    CallSpec,
    MediaItem,
    ThinkingLevel,
    TokenEstimate,
    compute_cost_usd,
)

DEFAULT_THINKING_BUDGET: dict[ThinkingLevel, int] = {
    "NONE": 0,
    "LOW": 256,
    "MEDIUM": 1_024,
    "HIGH": 4_096,
}


def _try_load_tiktoken(encoding_name: str) -> Any | None:
    try:
        import tiktoken  # type: ignore[import-not-found]

        return tiktoken.get_encoding(encoding_name)
    except (ImportError, KeyError, ValueError, OSError):
        return None


class DefaultTokenEstimator:
    """Stdlib-first token estimator with optional tiktoken and EWMA calibration support."""

    def __init__(
        self,
        *,
        chars_per_token: float = 4.0,
        use_tiktoken: bool = True,
        tiktoken_encoding: str = "cl100k_base",
        default_output_p50: int = 512,
        output_p90_multiplier: float = 1.6,
        min_calibration_samples: int = 5,
        ratio_clamp: tuple[float, float] = (0.5, 4.0),
        image_base_tokens: int = 258,
        video_tokens_per_sec: float = 290.0,
        audio_tokens_per_sec: float = 32.0,
        document_default_tokens: int = 512,
        thinking_budgets: dict[ThinkingLevel, int] | None = None,
    ) -> None:
        if chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")
        self.chars_per_token = chars_per_token
        self.default_output_p50 = default_output_p50
        self.output_p90_multiplier = output_p90_multiplier
        self.min_calibration_samples = min_calibration_samples
        self.ratio_clamp = ratio_clamp
        self.image_base_tokens = image_base_tokens
        self.video_tokens_per_sec = video_tokens_per_sec
        self.audio_tokens_per_sec = audio_tokens_per_sec
        self.document_default_tokens = document_default_tokens
        self.thinking_budgets = dict(thinking_budgets or DEFAULT_THINKING_BUDGET)

        self._encoding_name = tiktoken_encoding
        self._tiktoken_enc = _try_load_tiktoken(tiktoken_encoding) if use_tiktoken else None

    def _count_text_tokens(self, text: str) -> int:
        if not text:
            return 0
        if self._tiktoken_enc is not None:
            return len(self._tiktoken_enc.encode(text))
        return max(1, math.ceil(len(text) / self.chars_per_token))

    def _estimate_media_tokens(self, item: MediaItem) -> int:
        if item.kind == "image":
            if item.width and item.height and item.width > 0 and item.height > 0:
                if item.width <= 384 and item.height <= 384:
                    return self.image_base_tokens
                tiles_x = math.ceil(item.width / 768.0)
                tiles_y = math.ceil(item.height / 768.0)
                return max(self.image_base_tokens, tiles_x * tiles_y * self.image_base_tokens)
            return self.image_base_tokens
        if item.kind == "video":
            duration = item.duration_sec if (item.duration_sec and item.duration_sec > 0) else 10.0
            fps = item.fps if item.fps > 0 else 1.0
            return max(1, math.ceil(duration * fps * self.video_tokens_per_sec))
        if item.kind == "audio":
            duration = item.duration_sec if (item.duration_sec and item.duration_sec > 0) else 10.0
            return max(1, math.ceil(duration * self.audio_tokens_per_sec))
        # document
        if item.size_bytes and item.size_bytes > 0:
            return max(self.document_default_tokens, math.ceil(item.size_bytes / 16.0))
        return self.document_default_tokens

    def estimate(
        self,
        spec: CallSpec,
        profile: AccountProfile,
        calibration: CalibrationStats | None = None,
    ) -> TokenEstimate:
        combined_text = (
            f"{spec.system_text}\n{spec.prompt_text}"
            if (spec.system_text and spec.prompt_text)
            else (spec.system_text or spec.prompt_text)
        )
        cache_chars = max(0, min(spec.cache_prefix_chars, len(combined_text)))
        cached_text = combined_text[:cache_chars]
        uncached_text = combined_text[cache_chars:]

        raw_cached_tokens = self._count_text_tokens(cached_text)
        raw_text_tokens = self._count_text_tokens(uncached_text)
        raw_media_tokens = sum(self._estimate_media_tokens(m) for m in spec.media_items)
        raw_uncached_input = raw_text_tokens + raw_media_tokens

        base_method = (
            f"tiktoken:{self._encoding_name}"
            if self._tiktoken_enc is not None
            else f"heuristic_char{self.chars_per_token:g}"
        )

        has_calibration = (
            calibration is not None and calibration.sample_count >= self.min_calibration_samples
        )
        cal_samples = calibration.sample_count if calibration is not None else 0

        if has_calibration and calibration is not None:
            low, high = self.ratio_clamp
            ratio = max(low, min(high, calibration.input_ratio_ewma))
            input_tokens = max(0, math.ceil(raw_uncached_input * ratio))
            cached_tokens = max(0, math.ceil(raw_cached_tokens * ratio))
            output_p50 = max(1, calibration.output_tokens_p50)
            output_p90 = max(output_p50, calibration.output_tokens_p90)
            thinking_p90 = (
                max(0, calibration.thinking_tokens_p90)
                if (profile.supports_thinking and spec.thinking_level != "NONE")
                else 0
            )
            if spec.expected_output_tokens is not None and spec.expected_output_tokens > 0:
                # Honor explicit caller hint as a floor/override blend when provided.
                output_p50 = spec.expected_output_tokens
                output_p90 = max(
                    spec.expected_output_tokens,
                    calibration.output_tokens_p90,
                )
            method = f"{base_method}+ewma"
        else:
            input_tokens = raw_uncached_input
            cached_tokens = raw_cached_tokens
            if spec.expected_output_tokens is not None and spec.expected_output_tokens > 0:
                output_p50 = spec.expected_output_tokens
            else:
                output_p50 = self.default_output_p50
            output_p90 = max(output_p50, math.ceil(output_p50 * self.output_p90_multiplier))
            thinking_p90 = (
                self.thinking_budgets.get(spec.thinking_level, 0)
                if profile.supports_thinking
                else 0
            )
            method = base_method

        # Respect profile's max_output_tokens ceiling.
        output_p50 = min(output_p50, profile.max_output_tokens)
        output_p90 = min(output_p90, profile.max_output_tokens)

        cost_usd = compute_cost_usd(
            profile,
            input_tokens=input_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens=output_p90,
            thinking_tokens=thinking_p90,
        )

        return TokenEstimate(
            input_tokens=input_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens_p50=output_p50,
            output_tokens_p90=output_p90,
            thinking_tokens_p90=thinking_p90,
            estimated_cost_usd=cost_usd,
            calibration_samples=cal_samples,
            estimation_method=method,
            raw_input_tokens=raw_uncached_input,
            raw_cached_input_tokens=raw_cached_tokens,
        )
