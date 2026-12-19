"""Bounded multi-turn ConversationalDraftEngine with 0-token local intent routing."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .models import PipelineResult
from .pipeline import DefaultPayloadMerger, StructuredPipeline
from .protocols import DraftModelClient, IntentRouter

DialogueStatus = Literal[
    "collecting",
    "draft_ready",
    "max_turns_reached",
    "handled_locally",
]

_DEFAULT_DIALOGUE_TEMPLATE = (
    "Update the structured JSON draft using ONLY the latest user message.\n"
    "Return ONLY a valid JSON object (preserving existing fields unless updated).\n\n"
    "Current draft JSON:\n{draft_json}\n\n"
    "Missing required fields: {missing_fields}\n\n"
    "Recent messages:\n{history}\n\n"
    "Latest user message:\n{user_message}"
)


@dataclass(frozen=True)
class ChatMessage:
    """Single message in bounded conversation history."""

    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class LocalIntentResult:
    """Result returned by a 0-token IntentRouter."""

    handled: bool
    reply_text: str = ""
    draft_patch: Mapping[str, Any] | None = None
    intent_name: str = ""


@dataclass(frozen=True)
class DialogueConfig:
    """Configuration for ConversationalDraftEngine."""

    max_turns: int = 6
    history_window: int = 4
    max_message_chars: int = 500
    thinking_level: str = "LOW"
    required_fields: tuple[str, ...] = ()
    protected_keys: tuple[str, ...] = ()
    prompt_template: str | None = None

    def __post_init__(self) -> None:
        if self.max_turns < 1:
            raise ValueError(f"max_turns must be >= 1, got {self.max_turns}")
        if self.history_window < 0:
            raise ValueError(f"history_window must be >= 0, got {self.history_window}")
        if self.max_message_chars <= 0:
            raise ValueError(f"max_message_chars must be > 0, got {self.max_message_chars}")


@dataclass(frozen=True)
class DialogueState:
    """Immutable state carried between ConversationalDraftEngine turns."""

    turn_count: int = 0
    current_draft: Mapping[str, Any] = field(default_factory=dict)
    recent_messages: tuple[ChatMessage, ...] = ()
    status: DialogueStatus = "collecting"


@dataclass(frozen=True)
class DialogueTurnResult:
    """Outcome of a single ConversationalDraftEngine.step() call."""

    state: DialogueState
    reply_text: str
    missing_fields: tuple[str, ...]
    used_llm: bool
    local_intent: str | None = None
    pipeline_result: PipelineResult | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0


def _is_field_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return len(value) > 0
    return True


def _missing_fields(
    draft: Mapping[str, Any],
    required_fields: Sequence[str],
) -> tuple[str, ...]:
    return tuple(f for f in required_fields if not _is_field_present(draft.get(f)))


def _truncate(text: str, limit: int) -> str:
    return text[:limit] if len(text) > limit else text


def _append_history(
    existing: tuple[ChatMessage, ...],
    new_messages: Sequence[ChatMessage],
    *,
    window: int,
    max_chars: int,
) -> tuple[ChatMessage, ...]:
    if window <= 0:
        return ()
    bounded_new = [ChatMessage(role=m.role, content=_truncate(m.content, max_chars)) for m in new_messages]
    combined = (*existing, *bounded_new)
    return combined[-window:]


class ConversationalDraftEngine:
    """Bounded multi-turn structured draft collector with 0-token local intent bypass."""

    def __init__(
        self,
        *,
        pipeline: StructuredPipeline,
        model_client: DraftModelClient,
        intent_router: IntentRouter | None = None,
        config: DialogueConfig | None = None,
    ) -> None:
        self.pipeline = pipeline
        self.model_client = model_client
        self.intent_router = intent_router
        self.config = config or DialogueConfig()
        self._merger = DefaultPayloadMerger(deep=False)

    def _build_prompt(
        self,
        *,
        draft: Mapping[str, Any],
        missing: tuple[str, ...],
        history: tuple[ChatMessage, ...],
        user_message: str,
    ) -> str:
        template = self.config.prompt_template or _DEFAULT_DIALOGUE_TEMPLATE
        history_slice = history[-self.config.history_window :] if self.config.history_window > 0 else ()
        history_str = (
            "\n".join(
                f"{m.role}: {_truncate(m.content, self.config.max_message_chars)}"
                for m in history_slice
            )
            or "(none)"
        )
        return template.format(
            draft_json=json.dumps(dict(draft), ensure_ascii=False, separators=(",", ":")),
            missing_fields=", ".join(missing) if missing else "(none)",
            history=history_str,
            user_message=_truncate(user_message, self.config.max_message_chars),
        )

    def step(self, state: DialogueState, user_message: str) -> DialogueTurnResult:
        cfg = self.config

        # 1. Hard turn cap (0 tokens)
        if state.turn_count >= cfg.max_turns:
            missing = _missing_fields(state.current_draft, cfg.required_fields)
            capped_state = DialogueState(
                turn_count=state.turn_count,
                current_draft=dict(state.current_draft),
                recent_messages=state.recent_messages,
                status="max_turns_reached",
            )
            return DialogueTurnResult(
                state=capped_state,
                reply_text="Maximum conversation turns reached.",
                missing_fields=missing,
                used_llm=False,
            )

        # 2. 0-token local intent router
        if self.intent_router is not None:
            local = self.intent_router.route(user_message, state.current_draft)
            if local is not None and local.handled:
                updated_draft = (
                    self._merger.merge(
                        state.current_draft,
                        local.draft_patch,
                        protected_keys=frozenset(cfg.protected_keys),
                    )
                    if local.draft_patch
                    else dict(state.current_draft)
                )
                missing = _missing_fields(updated_draft, cfg.required_fields)
                reply = local.reply_text or "Updated."
                new_history = _append_history(
                    state.recent_messages,
                    (
                        ChatMessage(role="user", content=user_message),
                        ChatMessage(role="assistant", content=reply),
                    ),
                    window=cfg.history_window,
                    max_chars=cfg.max_message_chars,
                )
                new_state = DialogueState(
                    turn_count=state.turn_count + 1,
                    current_draft=updated_draft,
                    recent_messages=new_history,
                    status="handled_locally",
                )
                return DialogueTurnResult(
                    state=new_state,
                    reply_text=reply,
                    missing_fields=missing,
                    used_llm=False,
                    local_intent=local.intent_name or "local",
                )

        # 3. Compressed LLM turn
        pre_missing = _missing_fields(state.current_draft, cfg.required_fields)
        prompt = self._build_prompt(
            draft=state.current_draft,
            missing=pre_missing,
            history=state.recent_messages,
            user_message=user_message,
        )
        resp = self.model_client.complete(prompt, thinking_level=cfg.thinking_level)
        pipe_res = self.pipeline.run(
            resp.text,
            base_payload=state.current_draft,
            protected_keys=cfg.protected_keys,
        )

        updated_draft = (
            dict(pipe_res.payload)
            if pipe_res.payload is not None
            else dict(state.current_draft)
        )
        post_missing = _missing_fields(updated_draft, cfg.required_fields)
        status: DialogueStatus = (
            "draft_ready" if (pipe_res.succeeded and not post_missing) else "collecting"
        )
        reply = (
            "Draft ready."
            if status == "draft_ready"
            else (
                f"Need: {', '.join(post_missing)}"
                if post_missing
                else "Please clarify the remaining details."
            )
        )
        new_history = _append_history(
            state.recent_messages,
            (
                ChatMessage(role="user", content=user_message),
                ChatMessage(role="assistant", content=reply),
            ),
            window=cfg.history_window,
            max_chars=cfg.max_message_chars,
        )
        in_tok = resp.input_tokens + sum(a.input_tokens for a in pipe_res.repair_attempts)
        out_tok = resp.output_tokens + sum(a.output_tokens for a in pipe_res.repair_attempts)
        think_tok = resp.thinking_tokens + sum(
            a.thinking_tokens for a in pipe_res.repair_attempts
        )

        new_state = DialogueState(
            turn_count=state.turn_count + 1,
            current_draft=updated_draft,
            recent_messages=new_history,
            status=status,
        )
        return DialogueTurnResult(
            state=new_state,
            reply_text=reply,
            missing_fields=post_missing,
            used_llm=True,
            pipeline_result=pipe_res,
            input_tokens=in_tok,
            output_tokens=out_tok,
            thinking_tokens=think_tok,
        )
