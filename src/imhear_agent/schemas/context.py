"""Server-assembled context for one resolved KRX symbol."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import AgentRequest, Contract, RunScope, Symbol, Text, Timestamp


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
