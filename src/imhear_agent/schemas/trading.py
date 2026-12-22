"""Draft handoff contracts only. No decision logic or execution authority."""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from .analysis import MarketResponse, NewsResponse
from .common import AgentResponse, Contract, Text, Timestamp
from .context import AccountSnapshot, AgentContext


class Decision(Contract):
    decision: Literal["BUY", "SELL", "HOLD"]
    reason_summary: Text
    risks: tuple[Text, ...]
    evidence_refs: tuple[Text, ...] = Field(min_length=1)


class DecisionResponse(AgentResponse[Decision]):
    # Legacy responses are readable, but only a server-stamped result can cross to Trading.
    cutoff_at: Timestamp | None = None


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


Side = Literal["BUY", "SELL"]
OrderType = Literal["LIMIT", "MARKET"]
Quantity = Annotated[int, Field(strict=True, gt=0, lt=10**12)]
Won = Annotated[str, StringConstraints(strip_whitespace=False, pattern=r"^[1-9][0-9]{0,11}$")]


class TradingRequest(TradingContext):
    # Direct draft requests may skip the analysis step.
    decision: DecisionResponse | None = None
    analyses: DecisionRequest | None = Field(default=None, repr=False)
    side: Side | None = None
    quantity: Quantity | None = None
    order_type: OrderType | None = None
    limit_price: Won | None = None

    @model_validator(mode="after")
    def check_request(self) -> Self:
        if self.decision:
            self.context.check_scope(self.decision)
            if self.decision.cutoff_at and self.decision.cutoff_at != self.context.cutoff_at:
                raise ValueError("Decision cutoff differs from request")
        if self.analyses and (
            self.analyses.context != self.context or self.analyses.account != self.account
        ):
            raise ValueError("Analysis context differs from request")
        if self.order_type == "MARKET" and self.limit_price is not None:
            raise ValueError("Market orders cannot specify a limit price")
        return self

    def input_prompt(self) -> str | None:
        """Ask before calling any tools. Never infer terms from a decision."""
        if self.side is None:
            return "매수와 매도 중 어느 쪽인가요?"
        if self.quantity is None:
            return "몇 주를 원하시나요?"
        if self.order_type is None:
            return "지정가와 시장가 중 어떤 주문을 원하시나요?"
        if self.order_type == "LIMIT" and self.limit_price is None:
            return "주당 지정 가격을 원 단위로 알려주세요."
        return None


class Draft(Contract):
    draft_id: Text
    side: Side
    quantity: Quantity
    order_type: OrderType
    limit_price: Won | None = None

    @model_validator(mode="after")
    def check_price(self) -> Self:
        if (self.order_type == "LIMIT") != (self.limit_price is not None):
            raise ValueError("Only limit drafts require a limit price")
        return self


TradingResponse = AgentResponse[Draft]
