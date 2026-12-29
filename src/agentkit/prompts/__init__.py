"""agentkit.prompts: Prefix-cache-stable persona, skill registry, router, and compiler."""

from .compiler import PromptCompiler
from .models import (
    CompiledPrompt,
    PersonaProfile,
    SkillMatch,
    SkillSelectionRequest,
    SkillSource,
    SkillSpec,
)
from .protocols import PromptPrefixCache, PromptRegistry, SkillRouter
from .registry import InMemoryPromptRegistry, load_skill_markdown, load_skills_from_dir
from .router import LRUPromptPrefixCache, RuleBasedSkillRouter

__all__ = [
    "CompiledPrompt",
    "InMemoryPromptRegistry",
    "LRUPromptPrefixCache",
    "PersonaProfile",
    "PromptCompiler",
    "PromptPrefixCache",
    "PromptRegistry",
    "RuleBasedSkillRouter",
    "SkillMatch",
    "SkillRouter",
    "SkillSelectionRequest",
    "SkillSource",
    "SkillSpec",
    "load_skill_markdown",
    "load_skills_from_dir",
]
