"""Offline unit tests for DefaultTokenEstimator."""

from __future__ import annotations

import math

from agentkit.budget import (
    AccountProfile,
    CalibrationStats,
    CallSpec,
    DefaultTokenEstimator,
    MediaItem,
)


def _profile(**overrides: object) -> AccountProfile:
    base = {
        "profile_id": "p1",
        "provider": "gemini",
        "account_id": "acct-1",
        "model": "gemini-test",
        "tier": "paid",
        "context_window": 128_000,
        "max_output_tokens": 2_048,
        "input_cost_per_1m": 1.00,
        "cached_input_cost_per_1m": 0.25,
        "output_cost_per_1m": 4.00,
        "thinking_cost_per_1m": 6.00,
        "supports_vision": True,
        "supports_video": True,
        "supports_thinking": True,
    }
    base.update(overrides)
    return AccountProfile(**base)  # type: ignore[arg-type]


def test_char_heuristic_and_cache_prefix_split() -> None:
    est = DefaultTokenEstimator(chars_per_token=4.0, use_tiktoken=False, default_output_p50=100)
    profile = _profile()
    spec = CallSpec(
        task_type="summarize",
        system_text="A" * 40,
        prompt_text="B" * 40,
        cache_prefix_chars=40,
    )
    result = est.estimate(spec, profile)

    assert result.estimation_method == "heuristic_char4"
    assert result.cached_input_tokens == 10
    # "\n" + 40 'B's = 41 chars -> ceil(41/4) = 11 tokens
    assert result.input_tokens == 11
    assert result.raw_cached_input_tokens == 10
    assert result.raw_input_tokens == 11
    assert result.raw_total_input_tokens == 21
    assert result.output_tokens_p50 == 100
    assert result.output_tokens_p90 == 160
    assert result.thinking_tokens_p90 == 0


def test_cache_prefix_clamped_to_total_text() -> None:
    est = DefaultTokenEstimator(chars_per_token=4.0, use_tiktoken=False)
    spec = CallSpec(task_type="chat", prompt_text="hello world", cache_prefix_chars=10_000)
    result = est.estimate(spec, _profile())

    assert result.cached_input_tokens == math.ceil(len("hello world") / 4.0)
    assert result.input_tokens == 0


def test_multimodal_estimates() -> None:
    est = DefaultTokenEstimator(
        use_tiktoken=False,
        image_base_tokens=258,
        video_tokens_per_sec=290.0,
        audio_tokens_per_sec=32.0,
        document_default_tokens=512,
    )
    profile = _profile()

    small_img = est.estimate(
        CallSpec(
            task_type="vision",
            media_items=(MediaItem(kind="image", width=320, height=240),),
        ),
        profile,
    )
    tiled_img = est.estimate(
        CallSpec(
            task_type="vision",
            media_items=(MediaItem(kind="image", width=1536, height=1024),),
        ),
        profile,
    )
    video = est.estimate(
        CallSpec(
            task_type="video",
            media_items=(MediaItem(kind="video", duration_sec=10.0, fps=2.0),),
        ),
        profile,
    )
    audio = est.estimate(
        CallSpec(
            task_type="audio",
            media_items=(MediaItem(kind="audio", duration_sec=5.0),),
        ),
        profile,
    )
    doc_default = est.estimate(
        CallSpec(
            task_type="doc",
            media_items=(MediaItem(kind="document"),),
        ),
        profile,
    )
    doc_sized = est.estimate(
        CallSpec(
            task_type="doc",
            media_items=(MediaItem(kind="document", size_bytes=16_000),),
        ),
        profile,
    )

    assert small_img.input_tokens == 258
    # 1536/768 = 2, ceil(1024/768) = 2 -> 4 tiles * 258 = 1032
    assert tiled_img.input_tokens == 1032
    assert video.input_tokens == 5_800
    assert audio.input_tokens == 160
    assert doc_default.input_tokens == 512
    assert doc_sized.input_tokens == 1_000


def test_max_output_tokens_cap_and_expected_hint() -> None:
    est = DefaultTokenEstimator(use_tiktoken=False, output_p90_multiplier=2.0)
    profile = _profile(max_output_tokens=300)

    result = est.estimate(
        CallSpec(task_type="gen", prompt_text="hi", expected_output_tokens=250),
        profile,
    )
    assert result.output_tokens_p50 == 250
    assert result.output_tokens_p90 == 300  # capped from 500


def test_calibrated_estimate_preserves_raw_input_tokens() -> None:
    est = DefaultTokenEstimator(
        chars_per_token=4.0,
        use_tiktoken=False,
        min_calibration_samples=5,
    )
    profile = _profile()
    cal = CalibrationStats(
        provider="gemini",
        model="gemini-test",
        task_type="extract",
        thinking_level="MEDIUM",
        sample_count=12,
        input_ratio_ewma=2.0,
        output_tokens_p50=200,
        output_tokens_p90=400,
        thinking_tokens_p50=300,
        thinking_tokens_p90=800,
    )
    spec = CallSpec(
        task_type="extract",
        system_text="S" * 40,
        prompt_text="P" * 40,
        cache_prefix_chars=40,
        thinking_level="MEDIUM",
    )

    result = est.estimate(spec, profile, calibration=cal)

    assert result.estimation_method == "heuristic_char4+ewma"
    assert result.calibration_samples == 12
    # Raw counts stay unscaled by ratio=2.0
    assert result.raw_cached_input_tokens == 10
    assert result.raw_input_tokens == 11
    assert result.raw_total_input_tokens == 21
    # Scaled counts multiply by EWMA ratio 2.0
    assert result.cached_input_tokens == 20
    assert result.input_tokens == 22
    assert result.output_tokens_p50 == 200
    assert result.output_tokens_p90 == 400
    assert result.thinking_tokens_p90 == 800

    # Expected cost uses calibrated worst-case tokens and separate pricing rates
    expected_cost = (
        (22 / 1_000_000.0) * 1.00
        + (20 / 1_000_000.0) * 0.25
        + (400 / 1_000_000.0) * 4.00
        + (800 / 1_000_000.0) * 6.00
    )
    assert math.isclose(result.estimated_cost_usd, expected_cost, rel_tol=1e-9)
