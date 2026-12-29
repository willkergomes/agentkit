"""Three-layer KV-cache-stable prompt compiler for agentkit.prompts."""

from __future__ import annotations

import hashlib
import math
import string
from collections.abc import Sequence

from .models import CompiledPrompt, PersonaProfile, SkillSelectionRequest, SkillSpec
from .protocols import PromptPrefixCache, PromptRegistry, SkillRouter
from .router import LRUPromptPrefixCache, RuleBasedSkillRouter


def _render_static_prefix(
    persona: PersonaProfile,
    selected_skills: Sequence[SkillSpec],
    unselected_skills: Sequence[SkillSpec],
    *,
    include_skill_index: bool,
) -> str:
    sections = [f"[ROLE: {persona.role}]\n{persona.system_preamble}"]
    if persona.output_contract:
        sections.append(f"[OUTPUT CONTRACT]\n{persona.output_contract}")
    if selected_skills:
        active_blocks = "\n\n".join(
            f"## Skill: {skill.skill_id} (v{skill.version})\n{skill.instructions}"
            for skill in selected_skills
        )
        sections.append(f"[ACTIVE SKILLS]\n{active_blocks}")
    if include_skill_index and unselected_skills:
        index_lines = "\n".join(
            f"- {skill.skill_id}: {skill.summary}" for skill in unselected_skills
        )
        sections.append(f"[AVAILABLE SKILLS]\n{index_lines}")
    return "\n\n".join(sections)


def _hash_tuple(payload: object) -> str:
    return hashlib.sha256(repr(payload).encode("utf-8")).hexdigest()


class PromptCompiler:
    """Compile personas, routed skills, dynamic context, and user text into 3 layers."""

    def __init__(
        self,
        registry: PromptRegistry,
        *,
        router: SkillRouter | None = None,
        prefix_cache: PromptPrefixCache | None = None,
    ) -> None:
        self._registry = registry
        self._router: SkillRouter = router if router is not None else RuleBasedSkillRouter()
        self._prefix_cache: PromptPrefixCache = (
            prefix_cache if prefix_cache is not None else LRUPromptPrefixCache()
        )

    def compile(self, request: SkillSelectionRequest) -> CompiledPrompt:
        """Compile request into a CompiledPrompt keeping Layer 1 immutable and cached."""
        persona = self._registry.get_persona(request.persona_id)
        all_skills = self._registry.list_skills()
        skill_by_id = {skill.skill_id: skill for skill in all_skills}

        selected_matches = self._router.select(persona, all_skills, request)
        selected_skills = tuple(
            skill_by_id[match.skill_id]
            if match.skill_id in skill_by_id
            else self._registry.get_skill(match.skill_id)
            for match in selected_matches
        )
        selected_id_set = {match.skill_id for match in selected_matches}
        allowed = None if persona.allowed_skills is None else set(persona.allowed_skills)
        unselected_skills = tuple(
            sorted(
                (
                    skill
                    for skill in all_skills
                    if (allowed is None or skill.skill_id in allowed)
                    and skill.skill_id not in selected_id_set
                ),
                key=lambda skill: skill.skill_id,
            )
        )
        unselected_skill_ids = tuple(skill.skill_id for skill in unselected_skills)

        lookup_key = _hash_tuple(
            (
                persona.persona_id,
                persona.version,
                persona.role,
                persona.system_preamble,
                persona.output_contract,
                tuple(
                    (skill.skill_id, skill.version, skill.instructions)
                    for skill in selected_skills
                ),
                request.include_skill_index,
                (
                    tuple((skill.skill_id, skill.summary) for skill in unselected_skills)
                    if request.include_skill_index
                    else ()
                ),
            )
        )

        cached_prefix = self._prefix_cache.get(lookup_key)
        if cached_prefix is not None:
            static_prefix = cached_prefix
            cache_hit = True
        else:
            static_prefix = _render_static_prefix(
                persona,
                selected_skills,
                unselected_skills,
                include_skill_index=request.include_skill_index,
            )
            self._prefix_cache.put(lookup_key, static_prefix)
            cache_hit = False

        if request.context_blocks:
            rendered_blocks: list[str] = []
            for key in sorted(request.context_blocks):
                value = request.context_blocks[key]
                if request.variables:
                    value = string.Template(value).safe_substitute(request.variables)
                rendered_blocks.append(f"[CONTEXT: {key}]\n{value}")
            system_text = static_prefix + "\n\n" + "\n\n".join(rendered_blocks)
        else:
            system_text = static_prefix

        user_text = (
            string.Template(request.user_input).safe_substitute(request.variables)
            if request.variables
            else request.user_input
        )

        cache_prefix_chars = len(static_prefix)
        cache_key = hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()[:16]
        prompt_fingerprint = _hash_tuple(
            (
                persona.persona_id,
                persona.version,
                tuple((skill.skill_id, skill.version) for skill in selected_skills),
                static_prefix,
            )
        )
        estimated_static_tokens = max(1, math.ceil(cache_prefix_chars / 4))

        return CompiledPrompt(
            persona_id=persona.persona_id,
            persona_version=persona.version,
            system_text=system_text,
            user_text=user_text,
            static_prefix=static_prefix,
            cache_prefix_chars=cache_prefix_chars,
            cache_key=cache_key,
            prompt_fingerprint=prompt_fingerprint,
            selected_skills=selected_matches,
            unselected_skill_ids=unselected_skill_ids,
            estimated_static_tokens=estimated_static_tokens,
            cache_hit=cache_hit,
        )
