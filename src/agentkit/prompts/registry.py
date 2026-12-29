"""In-memory prompt registry and stdlib Markdown frontmatter skill loaders."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .models import PersonaProfile, SkillSpec

_KNOWN_FRONTMATTER_KEYS = frozenset(
    {"skill_id", "summary", "version", "priority", "tags", "keywords", "task_types", "token_hint"}
)


class InMemoryPromptRegistry:
    """Thread-safe in-memory registry returning personas and skills sorted by ID."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._personas: dict[str, PersonaProfile] = {}
        self._skills: dict[str, SkillSpec] = {}

    def register_persona(self, persona: PersonaProfile, *, overwrite: bool = False) -> None:
        """Register a persona profile, rejecting duplicates unless overwrite=True."""
        with self._lock:
            if not overwrite and persona.persona_id in self._personas:
                raise ValueError(f"Persona {persona.persona_id!r} is already registered")
            self._personas[persona.persona_id] = persona

    def register_skill(self, skill: SkillSpec, *, overwrite: bool = False) -> None:
        """Register a skill specification, rejecting duplicates unless overwrite=True."""
        with self._lock:
            if not overwrite and skill.skill_id in self._skills:
                raise ValueError(f"Skill {skill.skill_id!r} is already registered")
            self._skills[skill.skill_id] = skill

    def get_persona(self, persona_id: str) -> PersonaProfile:
        """Fetch a persona by ID or raise KeyError."""
        with self._lock:
            return self._personas[persona_id]

    def get_skill(self, skill_id: str) -> SkillSpec:
        """Fetch a skill by ID or raise KeyError."""
        with self._lock:
            return self._skills[skill_id]

    def list_personas(self) -> tuple[PersonaProfile, ...]:
        """Return all registered personas sorted by persona_id."""
        with self._lock:
            return tuple(self._personas[key] for key in sorted(self._personas))

    def list_skills(self) -> tuple[SkillSpec, ...]:
        """Return all registered skills sorted by skill_id."""
        with self._lock:
            return tuple(self._skills[key] for key in sorted(self._skills))


def _unquote_scalar(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_inline_list(raw: str, path: Path) -> list[str]:
    if not raw.endswith("]"):
        raise ValueError(f"Unterminated inline list {raw!r} in {path}")
    inner = raw[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            item = _unquote_scalar("".join(buf))
            if not item:
                raise ValueError(f"Empty item in inline list {raw!r} in {path}")
            items.append(item)
            buf.clear()
        else:
            buf.append(ch)
    if quote is not None:
        raise ValueError(f"Unterminated quote in inline list {raw!r} in {path}")
    tail = _unquote_scalar("".join(buf))
    if not tail:
        raise ValueError(f"Empty trailing item in inline list {raw!r} in {path}")
    items.append(tail)
    return items


def _parse_frontmatter(block: str, path: Path) -> dict[str, str | list[str]]:
    data: dict[str, str | list[str]] = {}
    current_list_key: str | None = None
    for line in block.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            target = data[current_list_key]
            assert isinstance(target, list)
            item = _unquote_scalar(stripped[2:])
            if item:
                target.append(item)
            continue
        if ":" not in line:
            raise ValueError(f"Invalid frontmatter line {line!r} in {path}")
        key_part, value_part = line.split(":", 1)
        key = key_part.strip()
        if not key:
            raise ValueError(f"Empty frontmatter key in {line!r} in {path}")
        raw_value = value_part.strip()
        if raw_value == "":
            data[key] = []
            current_list_key = key
        elif raw_value.startswith("["):
            data[key] = _parse_inline_list(raw_value, path)
            current_list_key = None
        else:
            data[key] = _unquote_scalar(raw_value)
            current_list_key = None
    return data


def _require_str_field(data: dict[str, str | list[str]], key: str, path: Path) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid required field {key!r} in {path}")
    return value.strip()


def _parse_int_field(data: dict[str, str | list[str]], key: str, path: Path) -> int:
    raw = data[key]
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        raise ValueError(f"Field {key!r} must be an integer in {path}")
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"Field {key!r} must be an integer in {path}, got {raw!r}") from exc


def _parse_list_field(data: dict[str, str | list[str]], key: str, path: Path) -> tuple[str, ...]:
    if key not in data:
        return ()
    raw = data[key]
    if isinstance(raw, list):
        return tuple(item.strip() for item in raw if item.strip())
    raise ValueError(f"Field {key!r} must be a list in {path}")


def load_skill_markdown(path: Path) -> SkillSpec:
    """Parse a Markdown skill file with stdlib YAML-like frontmatter into a SkillSpec."""
    lines = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"Missing opening frontmatter delimiter '---' in {path}")

    closing_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if closing_idx is None:
        raise ValueError(f"Unclosed frontmatter delimiter '---' in {path}")

    data = _parse_frontmatter("\n".join(lines[1:closing_idx]), path)
    body = "\n".join(lines[closing_idx + 1 :]).strip()
    if not body:
        raise ValueError(f"Skill body instructions must be non-empty in {path}")

    skill_id = _require_str_field(data, "skill_id", path)
    summary = _require_str_field(data, "summary", path)

    version_raw = data.get("version", "1.0")
    version = version_raw.strip() if isinstance(version_raw, str) else ""
    if not version:
        raise ValueError(f"Field 'version' must be a non-empty string in {path}")

    priority = _parse_int_field(data, "priority", path) if "priority" in data else 100

    token_hint: int | None = None
    if "token_hint" in data:
        raw_hint = data["token_hint"]
        if not (isinstance(raw_hint, str) and raw_hint.strip().lower() in ("", "null", "none")):
            token_hint = _parse_int_field(data, "token_hint", path)

    metadata: dict[str, Any] = {k: v for k, v in data.items() if k not in _KNOWN_FRONTMATTER_KEYS}
    return SkillSpec(
        skill_id=skill_id,
        summary=summary,
        instructions=body,
        version=version,
        priority=priority,
        tags=_parse_list_field(data, "tags", path),
        keywords=_parse_list_field(data, "keywords", path),
        task_types=_parse_list_field(data, "task_types", path),
        token_hint=token_hint,
        metadata=metadata,
    )


def load_skills_from_dir(directory: Path, *, pattern: str = "*.md") -> tuple[SkillSpec, ...]:
    """Load all matching Markdown skills from directory in sorted filename order."""
    if not directory.is_dir():
        raise FileNotFoundError(f"Skill directory not found: {directory}")
    files = sorted(path for path in directory.glob(pattern) if path.is_file())
    return tuple(load_skill_markdown(path) for path in files)
