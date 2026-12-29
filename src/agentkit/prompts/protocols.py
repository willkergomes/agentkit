"""PEP 544 runtime-checkable protocols for agentkit.prompts."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from .models import PersonaProfile, SkillMatch, SkillSelectionRequest, SkillSpec


@runtime_checkable
class PromptRegistry(Protocol):
    """Store supplying persona profiles and versioned skill specifications."""

    def get_persona(self, persona_id: str) -> PersonaProfile: ...

    def get_skill(self, skill_id: str) -> SkillSpec: ...

    def list_personas(self) -> tuple[PersonaProfile, ...]: ...

    def list_skills(self) -> tuple[SkillSpec, ...]: ...


@runtime_checkable
class SkillRouter(Protocol):
    """Policy selecting and canonically ordering skills for a request."""

    def select(
        self,
        persona: PersonaProfile,
        candidates: Sequence[SkillSpec],
        request: SkillSelectionRequest,
    ) -> tuple[SkillMatch, ...]: ...


@runtime_checkable
class PromptPrefixCache(Protocol):
    """Cache storing compiled Layer 1 static prompt prefixes by lookup key."""

    def get(self, key: str) -> str | None: ...

    def put(self, key: str, prefix: str) -> None: ...

    def invalidate(self, key: str | None = None) -> None: ...
