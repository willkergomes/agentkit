"""Offline tests for agentkit.prompts models, InMemoryPromptRegistry, and Markdown loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentkit.prompts import (
    InMemoryPromptRegistry,
    PersonaProfile,
    PromptRegistry,
    SkillSpec,
    load_skill_markdown,
    load_skills_from_dir,
)


def _make_persona(persona_id: str = "coder", role: str = "Staff Engineer") -> PersonaProfile:
    return PersonaProfile(
        persona_id=persona_id,
        role=role,
        system_preamble="Write concise Python.",
    )


def _make_skill(skill_id: str = "python-core", **overrides: object) -> SkillSpec:
    defaults: dict[str, object] = {
        "skill_id": skill_id,
        "summary": "Core Python guidelines.",
        "instructions": "Prefer stdlib and explicit types.",
    }
    defaults.update(overrides)
    return SkillSpec(**defaults)  # type: ignore[arg-type]


def test_models_validation_and_token_estimate() -> None:
    skill = _make_skill(instructions="abcd" * 5)
    assert skill.estimated_tokens() == 5

    hinted = _make_skill(instructions="a", token_hint=42)
    assert hinted.estimated_tokens() == 42

    tiny = _make_skill(instructions="a")
    assert tiny.estimated_tokens() == 1

    with pytest.raises(ValueError, match="skill_id"):
        _make_skill(skill_id="Bad_ID")
    with pytest.raises(ValueError, match="skill_id"):
        _make_skill(skill_id="valid-id\n")
    with pytest.raises(ValueError, match="summary"):
        _make_skill(summary="   ")
    with pytest.raises(ValueError, match="instructions"):
        _make_skill(instructions="")
    with pytest.raises(ValueError, match="version"):
        _make_skill(version="  ")
    with pytest.raises(ValueError, match="priority"):
        _make_skill(priority=True)
    with pytest.raises(ValueError, match="token_hint"):
        _make_skill(token_hint=0)
    with pytest.raises(ValueError, match="token_hint"):
        _make_skill(token_hint=True)

    persona = PersonaProfile(
        persona_id="agent.v1",
        role="  Reviewer  ",
        system_preamble="  Be thorough.  ",
        output_contract="  Return JSON.  ",
        max_skills=0,
        max_skill_tokens=100,
    )
    assert persona.role == "Reviewer"
    assert persona.system_preamble == "Be thorough."
    assert persona.output_contract == "Return JSON."

    with pytest.raises(ValueError, match="persona_id"):
        PersonaProfile(persona_id="Invalid!", role="R", system_preamble="P")
    with pytest.raises(ValueError, match="max_skills"):
        PersonaProfile(persona_id="ok", role="R", system_preamble="P", max_skills=-1)
    with pytest.raises(ValueError, match="max_skills"):
        PersonaProfile(persona_id="ok", role="R", system_preamble="P", max_skills=False)
    with pytest.raises(ValueError, match="max_skill_tokens"):
        PersonaProfile(persona_id="ok", role="R", system_preamble="P", max_skill_tokens=0)


def test_in_memory_registry_crud_sorting_and_protocol() -> None:
    registry = InMemoryPromptRegistry()
    assert isinstance(registry, PromptRegistry)

    p_b = _make_persona("beta")
    p_a = _make_persona("alpha")
    registry.register_persona(p_b)
    registry.register_persona(p_a)
    assert [p.persona_id for p in registry.list_personas()] == ["alpha", "beta"]
    assert registry.get_persona("alpha") == p_a

    with pytest.raises(ValueError, match="already registered"):
        registry.register_persona(_make_persona("alpha", role="Other"))
    registry.register_persona(_make_persona("alpha", role="Other"), overwrite=True)
    assert registry.get_persona("alpha").role == "Other"

    with pytest.raises(KeyError):
        registry.get_persona("missing")

    s_b = _make_skill("z-skill")
    s_a = _make_skill("a-skill")
    registry.register_skill(s_b)
    registry.register_skill(s_a)
    assert [s.skill_id for s in registry.list_skills()] == ["a-skill", "z-skill"]
    assert registry.get_skill("a-skill") == s_a

    with pytest.raises(ValueError, match="already registered"):
        registry.register_skill(_make_skill("a-skill", summary="New"))
    registry.register_skill(_make_skill("a-skill", summary="New"), overwrite=True)
    assert registry.get_skill("a-skill").summary == "New"

    with pytest.raises(KeyError):
        registry.get_skill("missing")


def test_load_skill_markdown_bom_lists_quotes_and_metadata(tmp_path: Path) -> None:
    md_file = tmp_path / "sql.md"
    content = (
        "---\r\n"
        "# leading comment\r\n"
        'skill_id: "sql-tuning"\r\n'
        "summary: 'Optimize SQL queries: plans & indexes'\r\n"
        'version: "2.1"\r\n'
        "priority: 25\r\n"
        "token_hint: 120\r\n"
        'tags: ["db, core", \'sqlite\']\r\n'
        "keywords:\r\n"
        "  - EXPLAIN QUERY PLAN\r\n"
        '  - "WAL mode"\r\n'
        "task_types: []\r\n"
        "owner: data-team\r\n"
        "---\r\n"
        "Always check indexes first.\r\n"
        "Use parameterized queries.\r\n"
    )
    # Write with UTF-8 BOM to validate Windows compatibility.
    md_file.write_bytes(content.encode("utf-8-sig"))

    spec = load_skill_markdown(md_file)
    assert spec.skill_id == "sql-tuning"
    assert spec.summary == "Optimize SQL queries: plans & indexes"
    assert spec.version == "2.1"
    assert spec.priority == 25
    assert spec.token_hint == 120
    assert spec.tags == ("db, core", "sqlite")
    assert spec.keywords == ("EXPLAIN QUERY PLAN", "WAL mode")
    assert spec.task_types == ()
    assert spec.metadata == {"owner": "data-team"}
    assert "Always check indexes first.\nUse parameterized queries." == spec.instructions


def test_load_skill_markdown_null_token_hint_and_defaults(tmp_path: Path) -> None:
    md_file = tmp_path / "minimal.md"
    md_file.write_text(
        "---\nskill_id: min-skill\nsummary: Minimal\ntoken_hint: null\n---\n\nDo the thing.\n",
        encoding="utf-8",
    )
    spec = load_skill_markdown(md_file)
    assert spec.version == "1.0"
    assert spec.priority == 100
    assert spec.token_hint is None
    assert spec.instructions == "Do the thing."


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("no frontmatter here", "Missing opening"),
        ("---\nskill_id: a\nsummary: s\n", "Unclosed frontmatter"),
        ("---\nskill_id: a\nsummary: s\n---\n   \n", "non-empty"),
        ("---\nsummary: s\n---\nbody", "skill_id"),
        ("---\nskill_id: a\n---\nbody", "summary"),
        ("---\nskill_id: a\nsummary: s\npriority: high\n---\nbody", "integer"),
        ("---\nskill_id: a\nsummary: s\ntoken_hint: abc\n---\nbody", "integer"),
        ("---\nskill_id: a\nsummary: s\ntags: [a, b\n---\nbody", "Unterminated inline list"),
        ("---\nskill_id: a\nsummary: s\ntags: ['a]\n---\nbody", "Unterminated quote"),
        ("---\nskill_id: a\nsummary: s\ntags: [a, ]\n---\nbody", "Empty trailing item"),
        ("---\nskill_id: a\nsummary: s\ntags: [a, , b]\n---\nbody", "Empty item"),
        ("---\nskill_id: a\nsummary: s\ntags: scalar\n---\nbody", "must be a list"),
        ("---\nskill_id: a\nsummary: s\nbadline\n---\nbody", "Invalid frontmatter line"),
        ("---\n: value\nskill_id: a\nsummary: s\n---\nbody", "Empty frontmatter key"),
        ("---\nskill_id: a\nsummary: s\nversion: [1]\n---\nbody", "non-empty string"),
        ("---\nskill_id: a\nsummary: s\npriority: [1]\n---\nbody", "must be an integer"),
    ],
)
def test_load_skill_markdown_errors(tmp_path: Path, content: str, match: str) -> None:
    md_file = tmp_path / "bad.md"
    md_file.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_skill_markdown(md_file)


def test_load_skills_from_dir_sorted_and_missing(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "b.md").write_text(
        "---\nskill_id: b-skill\nsummary: B\n---\nBody B", encoding="utf-8"
    )
    (skills_dir / "a.md").write_text(
        "---\nskill_id: a-skill\nsummary: A\n---\nBody A", encoding="utf-8"
    )
    (skills_dir / "ignore.txt").write_text("not markdown", encoding="utf-8")

    loaded = load_skills_from_dir(skills_dir)
    assert [s.skill_id for s in loaded] == ["a-skill", "b-skill"]

    with pytest.raises(FileNotFoundError):
        load_skills_from_dir(tmp_path / "does_not_exist")
