"""Immutable data models and validators for agentkit.prompts."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

SkillSource = Literal["default", "explicit", "routed"]

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def _validate_slug(value: str, field_name: str) -> str:
    if _SLUG_RE.fullmatch(value) is None:
        raise ValueError(
            f"{field_name} {value!r} must match {_SLUG_RE.pattern}"
        )
    return value


def _require_non_empty(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must be a non-empty string")
    return stripped


def _validate_positive_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_non_negative_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class SkillSpec:
    """Reusable, versioned capability block attachable to a compiled prompt."""

    skill_id: str
    summary: str
    instructions: str
    version: str = "1.0"
    priority: int = 100
    tags: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    task_types: tuple[str, ...] = ()
    token_hint: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _validate_slug(self.skill_id, "skill_id")
        object.__setattr__(self, "summary", _require_non_empty(self.summary, "summary"))
        object.__setattr__(
            self,
            "instructions",
            _require_non_empty(self.instructions, "instructions"),
        )
        object.__setattr__(self, "version", _require_non_empty(self.version, "version"))
        if isinstance(self.priority, bool):
            raise ValueError("priority must be an integer")  # noqa: TRY004
        if self.token_hint is not None:
            _validate_positive_int(self.token_hint, "token_hint")

    def estimated_tokens(self) -> int:
        """Return explicit token hint when set, otherwise a 4-chars/token estimate."""
        if self.token_hint is not None:
            return self.token_hint
        return max(1, math.ceil(len(self.instructions) / 4))


@dataclass(frozen=True)
class PersonaProfile:
    """Stable identity, contract, skill policy, and budget caps for an agent persona."""

    persona_id: str
    role: str
    system_preamble: str
    version: str = "1.0"
    output_contract: str = ""
    default_skills: tuple[str, ...] = ()
    allowed_skills: tuple[str, ...] | None = None
    default_thinking_level: str = "NONE"
    max_skills: int = 3
    max_skill_tokens: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _validate_slug(self.persona_id, "persona_id")
        object.__setattr__(self, "role", _require_non_empty(self.role, "role"))
        object.__setattr__(
            self,
            "system_preamble",
            _require_non_empty(self.system_preamble, "system_preamble"),
        )
        object.__setattr__(self, "version", _require_non_empty(self.version, "version"))
        object.__setattr__(self, "output_contract", self.output_contract.strip())
        _validate_non_negative_int(self.max_skills, "max_skills")
        if self.max_skill_tokens is not None:
            _validate_positive_int(self.max_skill_tokens, "max_skill_tokens")


@dataclass(frozen=True)
class SkillSelectionRequest:
    """Per-turn input describing persona, query, routing hints, and dynamic context."""

    persona_id: str
    user_input: str
    task_type: str = ""
    tags: tuple[str, ...] = ()
    explicit_skills: tuple[str, ...] = ()
    context_blocks: Mapping[str, str] = field(default_factory=dict)
    variables: Mapping[str, str] = field(default_factory=dict)
    include_skill_index: bool = False

    def __post_init__(self) -> None:
        _validate_slug(self.persona_id, "persona_id")


@dataclass(frozen=True)
class SkillMatch:
    """Selected skill record with deterministic score, match reasons, and origin."""

    skill_id: str
    score: float
    reasons: tuple[str, ...] = ()
    source: SkillSource = "routed"


@dataclass(frozen=True)
class CompiledPrompt:
    """Compiled 3-layer prompt preserving a cache-stable Layer 1 static prefix."""

    persona_id: str
    persona_version: str
    system_text: str
    user_text: str
    static_prefix: str
    cache_prefix_chars: int
    cache_key: str
    prompt_fingerprint: str
    selected_skills: tuple[SkillMatch, ...]
    unselected_skill_ids: tuple[str, ...]
    estimated_static_tokens: int
    cache_hit: bool = False
