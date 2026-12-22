"""One typed asynchronous step. Scheduling and retries belong to the caller."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Protocol, final

from pydantic import ValidationError

from imhear_agent.clients.llm import LLMClient, LLMError
from imhear_agent.schemas import (
    AccountSnapshot,
    AgentContext,
    AgentError,
    AgentResponse,
    DecisionRequest,
    DecisionResponse,
    MarketAnalysis,
    MarketResponse,
    NewsAnalysis,
    NewsResponse,
    TradingRequest,
    TradingResponse,
)
from imhear_agent.schemas.common import AgentRole as AgentRole
from imhear_agent.schemas.handoff import check_evidence, decision_stop, trading_stop
from imhear_agent.tools.executor import ScopedToolExecutor, ToolCallError


class ToolExecutor(Protocol):
    @property
    def role(self) -> AgentRole: ...

    @property
    def run_id(self) -> str: ...

    async def execute(self, *, name: str, arguments: Mapping[str, object]) -> Mapping[str, object]:
        """The caller injects an executor already scoped to this agent and run."""
        ...


class AgentExecutionError(Exception):
    """Expected dependency failure. Never copy provider messages to the response."""


class Agent[Input: (AgentContext, DecisionRequest, TradingRequest), Output: AgentResponse](ABC):
    role: AgentRole
    input_type: type[Input]
    output_type: type[Output]

    def __init__(self, *, llm: LLMClient, tools: ToolExecutor) -> None:
        self.llm = llm
        self.tools = tools

    @abstractmethod
    async def _run(self, request: Input) -> Output:
        """Implement one step without mutating shared state."""
        ...

    @final
    async def run(self, request: Input) -> Output:
        # Without a valid scope we cannot safely construct a correlated error.
        validated = self.input_type.model_validate(request)
        context = validated if isinstance(validated, AgentContext) else validated.context
        if (
            self.tools.role != self.role
            or self.tools.run_id != context.run_id
            or (
                isinstance(self.tools, ScopedToolExecutor)
                and self.tools.registry.trading_request is not None
                and self.tools.registry.trading_request != validated
            )
        ):
            return self._failure(
                context, "TOOL_SCOPE_MISMATCH", "도구 실행 범위가 다릅니다.", blocked=True
            )
        if isinstance(validated, DecisionRequest) and (stop := decision_stop(validated)):
            return stop
        if isinstance(validated, TradingRequest) and (stop := trading_stop(validated)):
            return stop
        try:
            raw = await self._run(validated)
            # Pydantic may coerce generic responses with an empty result across roles.
            if not isinstance(raw, self.output_type):
                return self._failure(context, "INVALID_AGENT_OUTPUT", "응답 유형이 다릅니다.")
            response = self.output_type.model_validate(raw)
        except ValidationError:
            return self._failure(context, "INVALID_AGENT_OUTPUT", "응답 형식을 확인할 수 없습니다.")
        except ToolCallError as exc:
            if exc.outcome.status == "NO_DATA":
                return self.output_type(
                    run_id=context.run_id,
                    context_version=context.context_version,
                    symbol=context.symbol,
                    status="NO_DATA",
                    message="조회된 데이터가 없습니다.",
                )
            error = exc.outcome.error
            if error is None:
                raise
            return self._failure(
                context, error.code, error.detail, blocked=exc.outcome.status == "BLOCKED"
            )
        except LLMError as exc:
            # Retrying an entire agent could repeat a side effect from an earlier step.
            return self._failure(context, exc.code, "모델 응답을 받을 수 없습니다.")
        except TimeoutError:
            return self._failure(context, "UPSTREAM_TIMEOUT", "응답 시간이 초과됐습니다.")
        except AgentExecutionError:
            return self._failure(context, "AGENT_EXECUTION_FAILED", "작업을 완료하지 못했습니다.")

        try:
            context.check_scope(response)
            if isinstance(validated, DecisionRequest) and response.result is not None:
                if response.cutoff_at is not None and response.cutoff_at != context.cutoff_at:
                    raise ValueError("Unexpected decision cutoff")
                check_evidence(validated, response.result)
                response = response.model_copy(update={"cutoff_at": context.cutoff_at})
            if isinstance(response.result, MarketAnalysis | NewsAnalysis):
                response.result.check_context(context)
        except ValueError:
            return self._failure(context, "INVALID_AGENT_OUTPUT", "분석 기준과 응답이 다릅니다.")
        return response

    def _failure(
        self, context: AgentContext, code: str, detail: str, *, blocked: bool = False
    ) -> Output:
        return self.output_type(
            run_id=context.run_id,
            context_version=context.context_version,
            symbol=context.symbol,
            status="BLOCKED" if blocked else "FAILED",
            error=AgentError(code=code, detail=detail, retryable=False),
        )


class MarketAgent(Agent[AgentContext, MarketResponse]):
    role = AgentRole.MARKET
    input_type = AgentContext
    output_type = MarketResponse


class NewsAgent(Agent[AgentContext, NewsResponse]):
    role = AgentRole.NEWS
    input_type = AgentContext
    output_type = NewsResponse


class DecisionAgent(Agent[DecisionRequest, DecisionResponse]):
    role = AgentRole.DECISION
    input_type = DecisionRequest
    output_type = DecisionResponse


class TradingAgent(Agent[TradingRequest, TradingResponse]):
    role = AgentRole.TRADING
    input_type = TradingRequest
    output_type = TradingResponse


def merge_analyses(
    context: AgentContext,
    *,
    market: MarketResponse,
    news: NewsResponse,
    account: AccountSnapshot | None = None,
) -> DecisionRequest:
    """Join two role-owned outputs once, preserving failures and the original context."""
    if not isinstance(market, MarketResponse) or not isinstance(news, NewsResponse):
        raise TypeError("Expected one typed response from each analysis role")
    return DecisionRequest(context=context, market=market, news=news, account=account)


def handoff_to_trading(
    order: TradingRequest, *, analyses: DecisionRequest, decision: DecisionResponse
) -> TradingRequest:
    """Attach evidence without deriving user intent, account or terms from a model result."""
    if order.context.intent != "ANALYZED_DRAFT" or order.decision or order.analyses:
        raise ValueError("Expected a new analysis-based draft request")
    return TradingRequest.model_validate(
        order.model_copy(update={"analyses": analyses, "decision": decision})
    )
