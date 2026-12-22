"""Only reviewed operations have an identifier. No generic dispatch or order execution."""

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Literal, Self

from pydantic import ConfigDict, Field, JsonValue, model_validator

from imhear_agent.schemas.common import AgentError, Contract, Text


class ToolGroup(StrEnum):
    FINANCE = "finance"
    NEWS_DISCLOSURE = "news_disclosure"
    PAPER = "paper"


class ToolName(StrEnum):
    GET_CHART = "get_chart"
    GET_QUOTE = "get_quote"
    SEARCH_DOCUMENTS = "search_documents"
    GET_ORDER = "get_order"
    CHECK_ORDER = "check_order"
    CREATE_DRAFT = "create_draft"

    @property
    def group(self) -> ToolGroup:
        return {
            ToolName.GET_CHART: ToolGroup.FINANCE,
            ToolName.GET_QUOTE: ToolGroup.FINANCE,
            ToolName.SEARCH_DOCUMENTS: ToolGroup.NEWS_DISCLOSURE,
            ToolName.GET_ORDER: ToolGroup.PAPER,
            ToolName.CHECK_ORDER: ToolGroup.PAPER,
            ToolName.CREATE_DRAFT: ToolGroup.PAPER,
        }[self]


class ToolPayload(Contract):
    model_config = ConfigDict(strict=True, str_strip_whitespace=False, allow_inf_nan=False)


class Tool(Contract):
    model_config = ConfigDict(str_strip_whitespace=False)
    name: ToolName
    description: str = Field(pattern=r"\S")
    input_type: type[ToolPayload]
    output_type: type[ToolPayload]
    handler: Callable[[ToolPayload], Awaitable[object]] = Field(repr=False)
    timeout_seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)


class ToolRequest(ToolPayload):
    name: str = Field(pattern=r"^\S+$")
    arguments: dict[str, JsonValue] = Field(repr=False)


class ToolResult(ToolPayload):
    run_id: Text
    status: Literal["SUCCESS", "NO_DATA", "BLOCKED", "FAILED"]
    result: dict[str, JsonValue] | None = Field(default=None, repr=False)
    error: AgentError | None = None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if self.status == "SUCCESS":
            if self.result is None or self.error is not None:
                raise ValueError("Success requires only a validated result")
        elif self.status == "NO_DATA":
            if self.result is not None or self.error is not None:
                raise ValueError("An empty lookup has no result or error")
        elif self.result is not None or self.error is None:
            raise ValueError("Failure requires only an error")
        return self


class ToolExecutionError(Exception):
    """Adapters translate expected dependency failures without exposing provider details."""


class ToolNoData(ToolExecutionError):
    """A read completed with no matching records."""


class ToolInputError(ToolExecutionError):
    """A validated argument is outside the request scope."""


class ToolOutputError(ToolExecutionError):
    """The upstream response failed adapter-level validation."""


class ToolAccessDenied(ToolExecutionError):
    """Definitive denial before any write, never an uncertain upstream outcome."""
