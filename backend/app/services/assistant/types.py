from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters_schema: dict[str, Any]
    read_only: bool = True

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema,
            },
        }


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ProviderMessage:
    role: str  # system | user | assistant | tool
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ActionProposalDraft:
    action_type: str
    payload: dict[str, Any]
    summary_text: str


@dataclass(frozen=True)
class ProviderResponse:
    content: str
    provider: str
    model: str
    tool_calls: tuple[ToolCall, ...] = ()
    proposed_actions: tuple[ActionProposalDraft, ...] = ()
    structured_data: dict[str, Any] | None = None
    tokens_used: int | None = None
    finish_reason: str = "stop"


@dataclass
class RunTrace:
    run_id: str
    provider: str
    model: str
    steps: int = 0
    tool_calls_made: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = "completed"
    tokens_used: int | None = None


class AIProviderError(Exception):
    """Sanitized provider error safe to surface to API callers (never contains secrets)."""

    def __init__(self, message: str, *, retryable: bool = False, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
