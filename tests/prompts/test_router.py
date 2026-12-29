"""Offline tests for RuleBasedSkillRouter and LRUPromptPrefixCache."""

from __future__ import annotations

import threading

import pytest

from agentkit.prompts import (
    LRUPromptPrefixCache,
    PersonaProfile,
    PromptPrefixCache,
    RuleBasedSkillRouter,
    SkillRouter,
    SkillSelectionRequest,
    SkillSpec,
)


def _skill(
    skill_id: str,
    *,
    priority: int = 100,
    tags: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
    task_types: tuple[str, ...] = (),
    token_hint: int = 10,
) -> SkillSpec:
    return SkillSpec(
        skill_id=skill_id,
        summary=f"Summary for {skill_id}",
        instructions=f"Instructions for {skill_id}",
        priority=priority,
        tags=tags,
        keywords=keywords,
        task_types=task_types,
        token_hint=token_hint,
    )


def test_router_protocols_and_validation() -> None:
    router = RuleBasedSkillRouter()
    cache = LRUPromptPrefixCache()
    assert isinstance(router, SkillRouter)
    assert isinstance(cache, PromptPrefixCache)

    with pytest.raises(ValueError, match="min_score"):
        RuleBasedSkillRouter(min_score=-0.1)
    with pytest.raises(ValueError, match="min_score"):
        RuleBasedSkillRouter(min_score=float("nan"))
    with pytest.raises(ValueError, match="min_score"):
        RuleBasedSkillRouter(min_score=True)

    with pytest.raises(ValueError, match="max_entries"):
        LRUPromptPrefixCache(max_entries=0)
    with pytest.raises(ValueError, match="max_entries"):
        LRUPromptPrefixCache(max_entries=True)
    with pytest.raises(ValueError, match="ttl_seconds"):
        LRUPromptPrefixCache(ttl_seconds=0)
    with pytest.raises(ValueError, match="ttl_seconds"):
        LRUPromptPrefixCache(ttl_seconds=float("inf"))


def test_router_scoring_allowlist_defaults_explicit_and_canonical_order() -> None:
    s_default_hi = _skill("def-hi", priority=50)
    s_default_lo = _skill("def-lo", priority=10)
    s_explicit = _skill("exp-skill", priority=5)
    s_task = _skill(
        "task-skill",
        priority=20,
        task_types=("BugFix",),
        tags=("python", "python"),
        keywords=("traceback", "Traceback"),
    )
    s_kw = _skill("kw-skill", priority=15, keywords=("sqlite",))
    s_blocked = _skill("blocked", priority=1, task_types=("bugfix",))
    s_low = _skill("low-skill", priority=30, keywords=("nomatch",))

    persona = PersonaProfile(
        persona_id="eng",
        role="Engineer",
        system_preamble="Work carefully.",
        default_skills=("def-hi", "def-lo", "blocked"),
        allowed_skills=(
            "def-hi",
            "def-lo",
            "exp-skill",
            "task-skill",
            "kw-skill",
            "low-skill",
        ),
        max_skills=3,
    )
    request = SkillSelectionRequest(
        persona_id="eng",
        user_input="Fix SQLite traceback please",
        task_type="bugfix",
        tags=("PYTHON",),
        explicit_skills=("def-hi", "exp-skill", "blocked"),
    )

    router = RuleBasedSkillRouter(min_score=1.0)
    candidates = [s_low, s_blocked, s_kw, s_default_hi, s_explicit, s_task, s_default_lo]
    selected_a = router.select(persona, candidates, request)
    selected_b = router.select(persona, list(reversed(candidates)), request)

    # Order invariant across candidate orderings: defaults first, then (priority, skill_id).
    assert selected_a == selected_b
    assert [m.skill_id for m in selected_a] == [
        "def-lo",
        "def-hi",
        "exp-skill",
        "kw-skill",
        "task-skill",
    ]
    by_id = {m.skill_id: m for m in selected_a}
    assert by_id["def-lo"].source == "default"
    assert by_id["def-lo"].reasons == ("default",)
    assert by_id["def-hi"].source == "default"
    assert by_id["exp-skill"].source == "explicit"
    assert by_id["exp-skill"].reasons == ("explicit",)
    assert by_id["task-skill"].score == 17.0
    assert by_id["task-skill"].reasons == (
        "task_type:BugFix",
        "tag:python",
        "keyword:traceback",
    )
    assert by_id["kw-skill"].score == 2.0
    assert by_id["kw-skill"].reasons == ("keyword:sqlite",)


def test_router_enforces_max_skills_and_max_skill_tokens() -> None:
    s_big_high = _skill("big-high", task_types=("audit",), token_hint=80, priority=1)
    s_med_mid = _skill("med-mid", tags=("sec",), token_hint=40, priority=2)
    s_small_low = _skill("small-low", keywords=("check",), token_hint=25, priority=3)
    s_extra = _skill("extra", keywords=("check",), token_hint=10, priority=4)

    persona = PersonaProfile(
        persona_id="auditor",
        role="Auditor",
        system_preamble="Audit strictly.",
        max_skills=2,
        max_skill_tokens=50,
    )
    request = SkillSelectionRequest(
        persona_id="auditor",
        user_input="Please check everything",
        task_type="audit",
        tags=("sec",),
    )

    selected = RuleBasedSkillRouter().select(
        persona, (s_big_high, s_med_mid, s_small_low, s_extra), request
    )
    # big-high (80) exceeds 50; med-mid (40) fits; small-low (25) exceeds remaining 10; extra (10) fits!
    assert [m.skill_id for m in selected] == ["med-mid", "extra"]

    persona_zero = PersonaProfile(
        persona_id="auditor",
        role="Auditor",
        system_preamble="Audit strictly.",
        max_skills=0,
    )
    assert RuleBasedSkillRouter().select(persona_zero, (s_big_high,), request) == ()


def test_lru_prefix_cache_eviction_ttl_invalidate_and_threads() -> None:
    now = [100.0]
    cache = LRUPromptPrefixCache(max_entries=2, ttl_seconds=10.0, clock=lambda: now[0])

    assert cache.get("a") is None
    assert cache.misses == 1
    assert cache.size == 0

    cache.put("a", "prefix-a")
    cache.put("b", "prefix-b")
    assert cache.size == 2

    # Refresh "a" so "b" becomes LRU.
    assert cache.get("a") == "prefix-a"
    assert cache.hits == 1

    # Inserting "c" evicts "b".
    cache.put("c", "prefix-c")
    assert cache.evictions == 1
    assert cache.get("b") is None
    assert cache.get("a") == "prefix-a"

    # Overwriting existing key refreshes timestamp without eviction.
    cache.put("a", "prefix-a-new")
    assert cache.size == 2
    assert cache.evictions == 1

    # Advance past TTL -> "c" expires (stored at 100.0), "a" updated at 100.0 also expires.
    now[0] = 110.0
    assert cache.get("c") is None
    assert cache.evictions == 2

    # Invalidate single key and full cache.
    cache.put("x", "px")
    cache.put("y", "py")
    cache.invalidate("x")
    assert cache.size == 1
    assert cache.get("x") is None
    cache.invalidate()
    assert cache.size == 0

    # Concurrent safety smoke check.
    threaded = LRUPromptPrefixCache(max_entries=16)

    def worker(idx: int) -> None:
        for step in range(25):
            key = f"k-{idx}-{step % 5}"
            threaded.put(key, f"val-{idx}-{step}")
            _ = threaded.get(key)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert threaded.size <= 16
    assert threaded.hits > 0
