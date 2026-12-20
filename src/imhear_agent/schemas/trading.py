"""Proposed handoff contracts only. No decision logic or execution authority."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .analysis import MarketResponse, NewsResponse
from .common import AgentResponse, Contract, Text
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


class DecisionRequest(TradingContext):
    market: MarketResponse
    news: NewsResponse

    @model_validator(mode="after")
    def check_analyses(self) -> Self:
        self.context.check_scope(self.market)
        self.context.check_scope(self.news)
        if self.market.result:
            self.market.result.check_context(self.context)
        if self.news.result:
            self.news.result.check_context(self.context)
        return self


class TradingRequest(TradingContext):
    # Direct draft requests may skip the analysis step.
    decision: DecisionResponse | None = None
    side: Literal["BUY", "SELL"] | None = None
    quantity: Annotated[int, Field(strict=True, gt=0)] | None = None

    @model_validator(mode="after")
    def check_decision(self) -> Self:
        if self.decision:
            self.context.check_scope(self.decision)
        return self


class Draft(Contract):
    draft_id: Text
    side: Literal["BUY", "SELL"]
    quantity: Annotated[int, Field(strict=True, gt=0)]


TradingResponse = AgentResponse[Draft]
