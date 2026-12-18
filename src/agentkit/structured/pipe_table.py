"""Compact pipe-delimited table serializer for low-token LLM prompts (ADR-018)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

_NEWLINE_RE = re.compile(r"[\r\n]+")


def _format_float(value: float) -> str:
    rounded = round(value, 4)
    if rounded == 0.0:
        return "0"
    formatted = f"{rounded:.4f}".rstrip("0").rstrip(".")
    return formatted if formatted else "0"


def _format_cell(value: Any, *, null_repr: str) -> str:
    if value is None:
        raw = null_repr
    elif isinstance(value, bool):
        raw = "true" if value else "false"
    elif isinstance(value, int):
        raw = str(value)
    elif isinstance(value, float):
        raw = _format_float(value)
    elif isinstance(value, (dict, list)):
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        raw = str(value)
    single_line = _NEWLINE_RE.sub(" ", raw)
    return single_line.replace("|", r"\|")


class PipeTableSerializer:
    """Serialize tabular row sequences into compact single-line pipe tables."""

    def serialize(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        columns: Sequence[str] | None = None,
        title: str | None = None,
        max_rows: int | None = None,
        omit_empty_columns: bool = False,
        null_repr: str = "",
    ) -> str:
        if not rows:
            return f"{title}\n(empty)" if title else "(empty)"

        truncated = 0
        displayed = rows
        if max_rows is not None and len(rows) > max_rows:
            shown = max(0, max_rows)
            displayed = rows[:shown]
            truncated = len(rows) - shown

        if columns is None:
            inferred: list[str] = []
            seen: set[str] = set()
            for row in rows:
                for key in row:
                    if key not in seen:
                        seen.add(key)
                        inferred.append(key)
            cols = inferred
        else:
            cols = list(columns)

        if omit_empty_columns and displayed:
            cols = [
                col
                for col in cols
                if any(row.get(col) is not None and row.get(col) != "" for row in displayed)
            ]

        lines: list[str] = []
        if title:
            lines.append(title)

        header = " | ".join(_format_cell(col, null_repr=null_repr) for col in cols)
        lines.append(header)
        for row in displayed:
            line = " | ".join(_format_cell(row.get(col), null_repr=null_repr) for col in cols)
            lines.append(line)

        if truncated > 0:
            lines.append(f"... ({truncated} more rows truncated)")

        return "\n".join(lines)
