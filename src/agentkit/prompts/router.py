"""Deterministic zero-token skill router and thread-safe LRU prefix cache."""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence

from .models import PersonaProfile, SkillMatch, SkillSelectionRequest, SkillSpec

_TASK_TYPE_WEIGHT = 10.0
_TAG_WEIGHT = 5.0
_KEYWORD_WEIGHT = 2.0


class RuleBasedSkillRouter:
    """Zero-token deterministic skill selector preserving canonical prefix ordering."""

    def __init__(self, min_score: float = 1.0) -> None:
        if isinstance(min_score, bool) or not math.isfinite(min_score) or min_score < 0:
            raise ValueError("min_score must be a finite number >= 0")
        self._min_score = float(min_score)

    def select(
        self,
        persona: PersonaProfile,
        candidates: Sequence[SkillSpec],
        request: SkillSelectionRequest,
    ) -> tuple[SkillMatch, ...]:
        """Select allowed default, explicit, and scored skills in canonical order."""
        allowed = None if persona.allowed_skills is None else set(persona.allowed_skills)
        candidate_map: dict[str, SkillSpec] = {}
        for skill in candidates:
            if allowed is not None and skill.skill_id not in allowed:
                continue
            candidate_map[skill.skill_id] = skill

        selected: dict[str, SkillMatch] = {}
        for skill_id in persona.default_skills:
            if skill_id in candidate_map and skill_id not in selected:
                selected[skill_id] = SkillMatch(skill_id, 0.0, ("default",), "default")
        for skill_id in request.explicit_skills:
            if skill_id in candidate_map and skill_id not in selected:
                selected[skill_id] = SkillMatch(skill_id, 0.0, ("explicit",), "explicit")

        ranked_dynamic = self._score_remaining(candidate_map, selected, request)
        routed_count = 0
        routed_tokens = 0
        for match, skill in ranked_dynamic:
            if routed_count >= persona.max_skills:
                break
            tokens = skill.estimated_tokens()
            if (
                persona.max_skill_tokens is not None
                and routed_tokens + tokens > persona.max_skill_tokens
            ):
                continue
            selected[skill.skill_id] = match
            routed_count += 1
            routed_tokens += tokens

        ordered = sorted(
            selected.values(),
            key=lambda m: (
                0 if m.source == "default" else 1,
                candidate_map[m.skill_id].priority,
                m.skill_id,
            ),
        )
        return tuple(ordered)

    def _score_remaining(
        self,
        candidate_map: dict[str, SkillSpec],
        selected: dict[str, SkillMatch],
        request: SkillSelectionRequest,
    ) -> list[tuple[SkillMatch, SkillSpec]]:
        req_task_type = request.task_type.strip().lower()
        req_tags = {tag.strip().lower() for tag in request.tags if tag.strip()}
        user_lower = request.user_input.lower()

        scored: list[tuple[SkillMatch, SkillSpec]] = []
        for skill in candidate_map.values():
            if skill.skill_id in selected:
                continue
            score = 0.0
            reasons: list[str] = []

            if req_task_type:
                for tt in skill.task_types:
                    if tt.strip().lower() == req_task_type:
                        score += _TASK_TYPE_WEIGHT
                        reasons.append(f"task_type:{tt}")
                        break

            seen_tags: set[str] = set()
            for tag in skill.tags:
                norm_tag = tag.strip().lower()
                if norm_tag in req_tags and norm_tag not in seen_tags:
                    seen_tags.add(norm_tag)
                    score += _TAG_WEIGHT
                    reasons.append(f"tag:{tag}")

            seen_keywords: set[str] = set()
            for kw in skill.keywords:
                norm_kw = kw.strip().lower()
                if norm_kw and norm_kw in user_lower and norm_kw not in seen_keywords:
                    seen_keywords.add(norm_kw)
                    score += _KEYWORD_WEIGHT
                    reasons.append(f"keyword:{kw}")

            if score >= self._min_score:
                scored.append((SkillMatch(skill.skill_id, score, tuple(reasons), "routed"), skill))

        scored.sort(key=lambda pair: (-pair[0].score, pair[1].priority, pair[1].skill_id))
        return scored


class LRUPromptPrefixCache:
    """Thread-safe bounded LRU cache with optional monotonic TTL for static prefixes."""

    def __init__(
        self,
        max_entries: int = 256,
        ttl_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if isinstance(max_entries, bool) or max_entries <= 0:
            raise ValueError("max_entries must be a positive integer")
        if ttl_seconds is not None and (
            isinstance(ttl_seconds, bool)
            or not math.isfinite(ttl_seconds)
            or ttl_seconds <= 0
        ):
            raise ValueError("ttl_seconds must be a finite number > 0 when provided")
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def _is_expired(self, stored_at: float, now: float) -> bool:
        return self._ttl_seconds is not None and (now - stored_at) >= self._ttl_seconds

    def get(self, key: str) -> str | None:
        """Return cached static prefix or None on miss/expiry, updating LRU order."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            prefix, stored_at = entry
            if self._is_expired(stored_at, self._clock()):
                del self._entries[key]
                self._evictions += 1
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return prefix

    def put(self, key: str, prefix: str) -> None:
        """Insert or refresh a cached prefix, evicting the least-recently-used entry."""
        with self._lock:
            now = self._clock()
            if key in self._entries:
                self._entries[key] = (prefix, now)
                self._entries.move_to_end(key)
                return
            while len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1
            self._entries[key] = (prefix, now)

    def invalidate(self, key: str | None = None) -> None:
        """Remove a single cache key, or clear all cached entries when key is None."""
        with self._lock:
            if key is None:
                self._entries.clear()
            else:
                self._entries.pop(key, None)

    @property
    def hits(self) -> int:
        with self._lock:
            return self._hits

    @property
    def misses(self) -> int:
        with self._lock:
            return self._misses

    @property
    def evictions(self) -> int:
        with self._lock:
            return self._evictions

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._entries)
