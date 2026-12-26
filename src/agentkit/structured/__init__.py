"""agentkit.structured: PipeTableSerializer, Extract -> Normalize -> Merge -> Verify -> Repair, and Dialogue."""

from .dialogue import (
    ChatMessage,
    ConversationalDraftEngine,
    DialogueConfig,
    DialogueState,
    DialogueStatus,
    DialogueTurnResult,
    LocalIntentResult,
)
from .extractor import (
    extract_json,
    strip_thinking_and_fences,
    strip_thinking_and_outer_fences,
    strip_thinking_blocks,
)
from .models import (
    ExtractionError,
    PipelineResult,
    RepairAttempt,
    RepairConfig,
    RepairResponse,
    RepairStage,
    VerificationResult,
)
from .normalizers import (
    CompositeNormalizer,
    FunctionNormalizer,
    apply_defaults,
    chain_normalizers,
    coerce_list_fields,
    coerce_numeric_fields,
    drop_unknown_keys,
    strip_strings,
)
from .pipe_table import PipeTableSerializer
from .pipeline import DefaultPayloadMerger, StructuredPipeline
from .protocols import (
    DraftModelClient,
    IntentRouter,
    Normalizer,
    PayloadMerger,
    RepairClient,
    Verifier,
)
from .pydantic_adapter import PydanticVerifier

__all__ = [
    "ChatMessage",
    "CompositeNormalizer",
    "ConversationalDraftEngine",
    "DefaultPayloadMerger",
    "DialogueConfig",
    "DialogueState",
    "DialogueStatus",
    "DialogueTurnResult",
    "DraftModelClient",
    "ExtractionError",
    "FunctionNormalizer",
    "IntentRouter",
    "LocalIntentResult",
    "Normalizer",
    "PayloadMerger",
    "PipeTableSerializer",
    "PipelineResult",
    "PydanticVerifier",
    "RepairAttempt",
    "RepairClient",
    "RepairConfig",
    "RepairResponse",
    "RepairStage",
    "StructuredPipeline",
    "VerificationResult",
    "Verifier",
    "apply_defaults",
    "chain_normalizers",
    "coerce_list_fields",
    "coerce_numeric_fields",
    "drop_unknown_keys",
    "extract_json",
    "strip_strings",
    "strip_thinking_and_fences",
    "strip_thinking_and_outer_fences",
    "strip_thinking_blocks",
]
