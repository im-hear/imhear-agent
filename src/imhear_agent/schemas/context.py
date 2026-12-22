"""Server-assembled context for one resolved KRX symbol."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import KST, AgentRequest, Contract, Day, RunScope, Symbol, Text, Timestamp


class QuoteSnapshot(Contract):
    quote_snapshot_id: Text
    symbol: Symbol
    dataset: Text
    source: Text
    price: Annotated[str, Field(pattern=r"^[1-9][0-9]{0,11}$")]
    currency: Literal["KRW"]
    as_of: Timestamp | None
    received_at: Timestamp
    status: Literal["fresh", "stale", "unverified", "sample"]

    previous_close_status: (
        Literal["AVAILABLE", "MISSING", "UNAVAILABLE", "INVALID", "NOT_APPLICABLE"] | None
    ) = None
    previous_close: Annotated[str, Field(pattern=r"^[1-9][0-9]{0,11}$")] | None = None
    previous_close_date: Day | None = None
    change_amount: str | None = None
    change_rate: str | None = None
    direction: Literal["UP", "DOWN", "FLAT"] | None = None

    @model_validator(mode="after")
    def check_change(self) -> Self:
        values = (
            self.previous_close,
            self.previous_close_date,
            self.change_amount,
            self.change_rate,
            self.direction,
        )
        if self.previous_close_status != "AVAILABLE":
            if any(value is not None for value in values):
                raise ValueError("Unexpected change without previous close")
            return self
        if (
            not self.previous_close
            or not self.previous_close_date
            or not self.as_of
            or self.status == "sample"
            or self.previous_close_date >= self.as_of.astimezone(KST).date().isoformat()
        ):
            raise ValueError("Invalid previous close reference")
        previous = Decimal(self.previous_close)
        amount = Decimal(self.price) - previous
        rate = (amount * 100 / previous).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        direction = "UP" if amount > 0 else "DOWN" if amount < 0 else "FLAT"
        # BigDecimal has no negative zero. Direction comes from the unrounded difference.
        if (self.change_amount, self.change_rate, self.direction) != (
            str(amount),
            str(rate if rate else abs(rate)),
            direction,
        ):
            raise ValueError("Inconsistent quote change")
        return self

    @model_validator(mode="after")
    def check_time(self) -> Self:
        if (self.as_of is None) != (self.status == "unverified"):
            raise ValueError("Only unverified quotes have no provider timestamp")
        return self


class AgentContext(RunScope):
    request: AgentRequest
    intent: Literal["MARKET", "NEWS", "ANALYSIS", "DECISION", "ORDER_DRAFT", "ANALYZED_DRAFT"]
    cutoff_at: Timestamp
    quote: QuoteSnapshot | None = None

    @model_validator(mode="after")
    def check_quote(self) -> Self:
        if self.quote:
            if self.quote.symbol != self.symbol:
                raise ValueError("Quote symbol differs from context")
            if self.quote.received_at > self.cutoff_at or (
                self.quote.as_of and self.quote.as_of > self.cutoff_at
            ):
                raise ValueError("Quote was not available at cutoff")
        return self

    def check_scope(self, response: RunScope) -> None:
        if (response.run_id, response.context_version, response.symbol) != (
            self.run_id,
            self.context_version,
            self.symbol,
        ):
            raise ValueError("Mismatched run, context version or symbol")


class AccountSnapshot(Contract):
    """Spring-authorized projection for this symbol only."""

    account_snapshot_id: Text
    symbol: Symbol
    as_of: Timestamp
    currency: Literal["KRW"]
    orderable_amount: Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")]
    held_quantity: Annotated[int, Field(strict=True, ge=0)]
