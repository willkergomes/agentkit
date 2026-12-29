"""Offline tests for PromptCompiler prefix-cache stability and 3-layer compilation."""

from __future__ import annotations

from collections.abc import Sequence

from agentkit.prompts import (
    InMemoryPromptRegistry,
    LRUPromptPrefixCache,
    PersonaProfile,
    PromptCompiler,
    SkillMatch,
    SkillSelectionRequest,
    SkillSpec,
)


class _StubRouter:
    def select(
        self,
        persona: PersonaProfile,
        candidates: Sequence[SkillSpec],
        request: SkillSelectionRequest,
    ) -> tuple[SkillMatch, ...]:
        del persona, candidates, request
        return (SkillMatch(skill_id="external-only", score=1.0, reasons=("stub",)),)


def _build_registry() -> InMemoryPromptRegistry:
    registry = InMemoryPromptRegistry()
    registry.register_persona(
        PersonaProfile(
            persona_id="architect",
            role="Principal Architect",
            system_preamble="Design modular stdlib-first Python systems.",
            version="2.0",
            output_contract="Return strict JSON.",
            default_skills=("core-style",),
            allowed_skills=("core-style", "sql-skill", "sec-skill"),
            max_skills=2,
        )
    )
    registry.register_skill(
        SkillSpec(
            skill_id="core-style",
            summary="Core style rules",
            instructions="Use PEP 544 Protocols.",
            version="1.0",
            priority=10,
        )
    )
    registry.register_skill(
        SkillSpec(
            skill_id="sql-skill",
            summary="SQLite WAL guidance",
            instructions="Use BEGIN IMMEDIATE under RLock.",
            version="1.2",
            priority=20,
            keywords=("sqlite",),
        )
    )
    registry.register_skill(
        SkillSpec(
            skill_id="sec-skill",
            summary="Security hygiene",
            instructions="Never log raw secrets.",
            version="1.0",
            priority=30,
            tags=("security",),
        )
    )
    registry.register_skill(
        SkillSpec(
            skill_id="forbidden-skill",
            summary="Disallowed skill",
            instructions="Should not appear.",
            version="1.0",
            priority=1,
            keywords=("sqlite",),
        )
    )
    return registry


def test_compiler_three_layers_and_cache_prefix_stability() -> None:
    registry = _build_registry()
    cache = LRUPromptPrefixCache()
    compiler = PromptCompiler(registry, prefix_cache=cache)

    req1 = SkillSelectionRequest(
        persona_id="architect",
        user_input="Optimize $target with sqlite",
        context_blocks={
            "zeta": "Row count: $rows",
            "alpha": "Repo: $repo",
        },
        variables={"target": "ledger", "rows": "1000", "repo": "agentkit"},
    )
    c1 = compiler.compile(req1)

    assert c1.cache_hit is False
    assert c1.persona_id == "architect"
    assert c1.persona_version == "2.0"
    assert c1.system_text.startswith(c1.static_prefix)
    assert c1.cache_prefix_chars == len(c1.static_prefix)
    assert len(c1.cache_key) == 16
    assert len(c1.prompt_fingerprint) == 64
    assert c1.estimated_static_tokens >= 1
    assert [m.skill_id for m in c1.selected_skills] == ["core-style", "sql-skill"]
    assert c1.unselected_skill_ids == ("sec-skill",)
    assert "forbidden-skill" not in c1.system_text
    assert "[OUTPUT CONTRACT]\nReturn strict JSON." in c1.static_prefix
    assert "## Skill: core-style (v1.0)" in c1.static_prefix
    assert "## Skill: sql-skill (v1.2)" in c1.static_prefix
    assert "[AVAILABLE SKILLS]" not in c1.static_prefix

    # Layer 2 blocks sorted canonically ("alpha" before "zeta") after static_prefix.
    dynamic_tail = c1.system_text[len(c1.static_prefix) :]
    assert dynamic_tail.index("[CONTEXT: alpha]\nRepo: agentkit") < dynamic_tail.index(
        "[CONTEXT: zeta]\nRow count: 1000"
    )
    assert c1.user_text == "Optimize ledger with sqlite"

    # Second turn changes context_blocks, variables, and user_input -> cache HIT, identical prefix!
    req2 = SkillSelectionRequest(
        persona_id="architect",
        user_input="Review sqlite transactions for $target",
        context_blocks={"alpha": "Repo: other"},
        variables={"target": "checkpoints"},
    )
    c2 = compiler.compile(req2)

    assert c2.cache_hit is True
    assert c2.static_prefix == c1.static_prefix
    assert c2.cache_key == c1.cache_key
    assert c2.prompt_fingerprint == c1.prompt_fingerprint
    assert c2.system_text.startswith(c1.static_prefix)
    assert c2.user_text == "Review sqlite transactions for checkpoints"
    assert cache.hits == 1
    assert cache.misses == 1


def test_compiler_skill_index_and_version_bump_invalidate_cache() -> None:
    registry = _build_registry()
    compiler = PromptCompiler(registry)

    req_idx = SkillSelectionRequest(
        persona_id="architect",
        user_input="Hello",
        include_skill_index=True,
    )
    c1 = compiler.compile(req_idx)
    assert c1.cache_hit is False
    assert "[AVAILABLE SKILLS]" in c1.static_prefix
    assert "- sec-skill: Security hygiene" in c1.static_prefix
    assert "- sql-skill: SQLite WAL guidance" in c1.static_prefix
    assert "forbidden-skill" not in c1.static_prefix
    assert c1.system_text == c1.static_prefix

    # Same request hits cache.
    c2 = compiler.compile(req_idx)
    assert c2.cache_hit is True

    # Bumping a selected skill version produces a cache miss and new fingerprint.
    registry.register_skill(
        SkillSpec(
            skill_id="core-style",
            summary="Core style rules",
            instructions="Use PEP 544 Protocols and frozen dataclasses.",
            version="1.1",
            priority=10,
        ),
        overwrite=True,
    )
    c3 = compiler.compile(req_idx)
    assert c3.cache_hit is False
    assert c3.cache_key != c1.cache_key
    assert c3.prompt_fingerprint != c1.prompt_fingerprint
    assert "## Skill: core-style (v1.1)" in c3.static_prefix


def test_compiler_without_optional_sections_and_custom_router() -> None:
    registry = InMemoryPromptRegistry()
    registry.register_persona(
        PersonaProfile(
            persona_id="minimal",
            role="Assistant",
            system_preamble="Be brief.",
        )
    )
    compiler = PromptCompiler(registry)
    compiled = compiler.compile(
        SkillSelectionRequest(persona_id="minimal", user_input="Ping $missing")
    )
    assert compiled.static_prefix == "[ROLE: Assistant]\nBe brief."
    assert compiled.system_text == compiled.static_prefix
    assert compiled.user_text == "Ping $missing"
    assert compiled.selected_skills == ()
    assert compiled.unselected_skill_ids == ()

    # Custom router returning a skill looked up directly via registry.get_skill().
    class _DirectRegistry(InMemoryPromptRegistry):
        def list_skills(self) -> tuple[SkillSpec, ...]:
            return ()

    direct = _DirectRegistry()
    direct.register_persona(
        PersonaProfile(persona_id="minimal", role="Assistant", system_preamble="Be brief.")
    )
    direct.register_skill(
        SkillSpec(
            skill_id="external-only",
            summary="External",
            instructions="Loaded via get_skill.",
        )
    )
    custom_compiled = PromptCompiler(direct, router=_StubRouter()).compile(
        SkillSelectionRequest(persona_id="minimal", user_input="Hi")
    )
    assert "## Skill: external-only (v1.0)" in custom_compiled.static_prefix
