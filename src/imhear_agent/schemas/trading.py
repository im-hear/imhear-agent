"""Proposed handoff contracts only. No decision logic or execution authority."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .analysis import MarketResponse, NewsResponse
from .common import AgentResponse, Contract, RunScope, Text
from .context import AccountSnapshot, AgentContext


class Decision(Contract):
    decision: Literal["BUY", "SELL", "HOLD"]
    reason_summary: Text
    risks: tuple[Text, ...]
    evidence_refs: tuple[Text, ...] = Field(min_length=1)


DecisionResponse = AgentResponse[Decision]


class TradingContext(Contract):
    context: AgentContext
    account: AccountSnapshot | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def check_account(self) -> Self:
        if self.account and (
            self.account.symbol != self.context.symbol
            or self.account.as_of > self.context.cutoff_at
        ):
            raise ValueError("Account snapshot outside analysis scope")
        return self

    def check_scope(self, response: RunScope) -> None:
        if (response.run_id, response.context_version, response.symbol) != (
            self.context.run_id,
            self.context.context_version,
            self.context.symbol,
        ):
            raise ValueError("Mismatched run, context version or symbol")


class DecisionRequest(TradingContext):
    market: MarketResponse
    news: NewsResponse

    @model_validator(mode="after")
    def check_analyses(self) -> Self:
        self.check_scope(self.market)
        self.check_scope(self.news)
        cutoff = self.context.cutoff_at
        if self.market.result:
            quote = self.context.quote
            for fact in self.market.result.facts:
                if fact.as_of > cutoff:
                    raise ValueError("Market fact after cutoff")
                if fact.name == "price" and (
                    quote is None
                    or fact.source_ref != quote.quote_snapshot_id
                    or fact.source != quote.source
                    or fact.value != quote.price
                    or fact.unit != quote.currency
                    or fact.as_of != quote.as_of
                ):
                    raise ValueError("Current price must match the quote snapshot")
        if self.news.result and any(
            max(ref.published_at, ref.collected_at) > cutoff
            for claim in self.news.result.claims
            for ref in claim.evidence
        ):
            raise ValueError("Document unavailable at cutoff")
        return self


class TradingRequest(TradingContext):
    # Direct draft requests may skip the analysis step.
    decision: DecisionResponse | None = None
    side: Literal["BUY", "SELL"] | None = None
    quantity: Annotated[int, Field(strict=True, gt=0)] | None = None

    @model_validator(mode="after")
    def check_decision(self) -> Self:
        if self.decision:
            self.check_scope(self.decision)
        return self


class Draft(Contract):
    draft_id: Text
    side: Literal["BUY", "SELL"]
    quantity: Annotated[int, Field(strict=True, gt=0)]


TradingResponse = AgentResponse[Draft]
