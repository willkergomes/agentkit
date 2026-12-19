"""Offline unit tests for ConversationalDraftEngine."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentkit.structured import (
    ConversationalDraftEngine,
    DialogueConfig,
    DialogueState,
    DraftModelClient,
    IntentRouter,
    LocalIntentResult,
    RepairConfig,
    RepairResponse,
    StructuredPipeline,
    VerificationResult,
)


class _AlwaysPassVerifier:
    def verify(self, payload: Mapping[str, Any]) -> VerificationResult:
        if payload.get("bad_flag"):
            return VerificationResult(passed=False, errors=("bad_flag must not be true",))
        return VerificationResult(passed=True)


class _FakeModelClient:
    def __init__(self, responses: list[RepairResponse]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    def complete(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        self.prompts.append(prompt)
        return self._responses.pop(0)


class _FakeRepairClient:
    def __init__(self, responses: list[RepairResponse]) -> None:
        self._responses = list(responses)

    def repair(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        return self._responses.pop(0)


class _LocalCommandRouter:
    def route(
        self,
        user_message: str,
        current_draft: Mapping[str, Any],
    ) -> LocalIntentResult | None:
        if user_message.strip().lower().startswith("/set-city "):
            city = user_message.strip()[10:].strip()
            return LocalIntentResult(
                handled=True,
                reply_text=f"City set to {city}.",
                draft_patch={"city": city, "tenant_id": "HIJACKED"},
                intent_name="set_city",
            )
        return None


def test_local_intent_router_bypass_respects_protected_keys_and_zero_llm_calls() -> None:
    router = _LocalCommandRouter()
    model = _FakeModelClient([])
    assert isinstance(router, IntentRouter)
    assert isinstance(model, DraftModelClient)

    engine = ConversationalDraftEngine(
        pipeline=StructuredPipeline(verifier=_AlwaysPassVerifier()),
        model_client=model,
        intent_router=router,
        config=DialogueConfig(
            required_fields=("city", "count"),
            protected_keys=("tenant_id",),
        ),
    )
    state = DialogueState(current_draft={"tenant_id": "t-123"})
    turn = engine.step(state, "/set-city Fortaleza")

    assert turn.used_llm is False
    assert turn.local_intent == "set_city"
    assert turn.state.status == "handled_locally"
    assert turn.state.turn_count == 1
    assert turn.state.current_draft == {"tenant_id": "t-123", "city": "Fortaleza"}
    assert turn.missing_fields == ("count",)
    assert model.prompts == []


def test_compressed_history_slot_filling_zero_false_presence_and_repair_tokens() -> None:
    model = _FakeModelClient(
        [
            # Turn 1: fills count=0 (must count as present!) and active=False (present!)
            RepairResponse(
                text='{"count": 0, "active": false}',
                input_tokens=50,
                output_tokens=15,
                thinking_tokens=5,
            ),
            # Turn 2: triggers repair (bad_flag=True), repair fixes it and fills city
            RepairResponse(
                text='{"city": "Recife", "bad_flag": true}',
                input_tokens=60,
                output_tokens=12,
                thinking_tokens=3,
            ),
        ]
    )
    repair = _FakeRepairClient(
        [
            RepairResponse(
                text='{"city": "Recife"}',
                input_tokens=20,
                output_tokens=8,
                thinking_tokens=2,
            )
        ]
    )
    engine = ConversationalDraftEngine(
        pipeline=StructuredPipeline(
            verifier=_AlwaysPassVerifier(),
            repair_client=repair,
            repair_config=RepairConfig(max_attempts=1),
        ),
        model_client=model,
        config=DialogueConfig(
            history_window=2,
            max_message_chars=15,
            required_fields=("city", "count", "active"),
        ),
    )

    state = DialogueState()
    t1 = engine.step(state, "0123456789ABCDEF_EXTRA")
    assert t1.used_llm is True
    assert t1.state.status == "collecting"
    assert t1.missing_fields == ("city",)
    # Truncation & history window bounded
    assert len(t1.state.recent_messages) == 2
    assert t1.state.recent_messages[0].content == "0123456789ABCDE"
    assert t1.input_tokens == 50 and t1.output_tokens == 15 and t1.thinking_tokens == 5

    t2 = engine.step(t1.state, "Recife please")
    assert t2.state.status == "draft_ready"
    assert t2.missing_fields == ()
    assert len(t2.state.recent_messages) == 2  # bounded to history_window=2
    # Aggregated LLM + repair tokens
    assert t2.input_tokens == 80
    assert t2.output_tokens == 20
    assert t2.thinking_tokens == 5


def test_max_turns_cap_and_protected_keys_immutability() -> None:
    model = _FakeModelClient(
        [
            RepairResponse(
                text='{"tenant_id": "EVIL", "city": "Natal"}',
                input_tokens=10,
                output_tokens=5,
            )
        ]
    )
    engine = ConversationalDraftEngine(
        pipeline=StructuredPipeline(verifier=_AlwaysPassVerifier()),
        model_client=model,
        config=DialogueConfig(
            max_turns=1,
            required_fields=("city",),
            protected_keys=("tenant_id",),
        ),
    )

    s0 = DialogueState(current_draft={"tenant_id": "safe-1"})
    t1 = engine.step(s0, "Natal")
    assert t1.state.turn_count == 1
    assert t1.state.current_draft["tenant_id"] == "safe-1"
    assert t1.state.status == "draft_ready"

    # Second step hits max_turns=1 with 0 LLM calls.
    t2 = engine.step(t1.state, "anything else")
    assert t2.used_llm is False
    assert t2.state.status == "max_turns_reached"
    assert t2.reply_text == "Maximum conversation turns reached."
    assert len(model.prompts) == 1
