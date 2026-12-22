"""Shared internal agent contracts. No HTTP or workflow dependencies."""

from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic.alias_generators import to_camel

KST = timezone(timedelta(hours=9))


def _calendar_day(value: str) -> str:
    date.fromisoformat(value)
    return value


Day = Annotated[
    str, Field(pattern=r"^[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}$"), AfterValidator(_calendar_day)
]
Text = Annotated[str, Field(min_length=1)]
Symbol = Annotated[str, Field(pattern=r"^[0-9]{6}$")]


def _require_timestamp(value: object) -> object:
    # AwareDatetime also accepts epoch seconds, which lose the source offset.
    if isinstance(value, datetime) or (isinstance(value, str) and "T" in value):
        return value
    raise ValueError("Expected an ISO timestamp with an offset")


Timestamp = Annotated[AwareDatetime, BeforeValidator(_require_timestamp)]


class Contract(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        serialize_by_alias=True,
        extra="forbid",
        frozen=True,
        revalidate_instances="always",
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )


class AgentRole(StrEnum):
    MARKET = "market"
    NEWS = "news"
    DECISION = "decision"
    TRADING = "trading"


class AgentRequest(Contract):
    query: Text = Field(repr=False)


class RunScope(Contract):
    run_id: Text
    context_version: Text
    symbol: Symbol


class AgentError(Contract):
    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]*$")]
    detail: Text
    retryable: bool = Field(strict=True)


class AgentResponse[T](RunScope):
    """A completed step, including non-success outcomes."""

    status: Literal[
        "SUCCESS",
        "PARTIAL",
        "NO_DATA",
        "INSUFFICIENT_EVIDENCE",
        "NEEDS_INPUT",
        "BLOCKED",
        "FAILED",
        "STOPPED",
    ]
    result: T | None = None
    error: AgentError | None = None
    message: Text | None = None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if (self.result is not None) != (self.status in {"SUCCESS", "PARTIAL"}):
            raise ValueError("Only SUCCESS and PARTIAL require a result")
        if (self.error is not None) != (self.status in {"FAILED", "PARTIAL", "BLOCKED"}):
            raise ValueError("Only FAILED, PARTIAL and BLOCKED require an error")
        if self.status in {"NEEDS_INPUT", "NO_DATA", "INSUFFICIENT_EVIDENCE"} and not self.message:
            raise ValueError("Explain the missing input, data or evidence")
        return self
