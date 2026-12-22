"""Server-bound paper trading ports. No credentials, transport or execution authority."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from threading import Lock
from typing import Literal, Protocol, Self
from uuid import UUID

from pydantic import Field, model_validator

from imhear_agent.clients.drafts import draft_body, parse_draft
from imhear_agent.schemas import Draft, TradingRequest
from imhear_agent.schemas.common import AgentRole, Timestamp
from imhear_agent.schemas.trading import Quantity, Side, Won

from .contracts import (
    Tool,
    ToolAccessDenied,
    ToolName,
    ToolNoData,
    ToolOutputError,
    ToolPayload,
)
from .executor import ScopedToolExecutor
from .registry import ToolRegistry


@dataclass(frozen=True, slots=True, repr=False)
class AccountBinding:
    """Identity supplied by the authenticated server, never by a tool call."""

    member_id: str
    account_id: str
    snapshot_id: str

    def __post_init__(self) -> None:
        for value in (self.member_id, self.account_id, self.snapshot_id):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError("Invalid account binding")


@dataclass(frozen=True, slots=True, repr=False)
class TradingScope:
    binding: AccountBinding
    request: TradingRequest
    order_number: str | None = None
    # Issued once per confirmed draft intent, persisted by the server across restarts.
    draft_key: UUID | None = None
    _claimed: Lock = field(default_factory=Lock, init=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.binding, AccountBinding):
            raise ValueError("Missing account binding")
        request = TradingRequest.model_validate(self.request)
        if not request.account or request.account.account_snapshot_id != self.binding.snapshot_id:
            raise ValueError("Account snapshot mismatch")
        if self.order_number is not None and (
            not isinstance(self.order_number, str) or not self.order_number.strip()
        ):
            raise ValueError("Invalid order reference")
        if self.draft_key is not None and (
            not isinstance(self.draft_key, UUID)
            or request.context.intent != "ORDER_DRAFT"
            or request.input_prompt() is not None
        ):
            raise ValueError("Draft requires an explicit, complete request")
        object.__setattr__(self, "request", request)

    def claim_draft(self) -> UUID:
        # A cancellation or ambiguous response must not reopen this intent.
        if self.draft_key is None or not self._claimed.acquire(blocking=False):
            raise ToolAccessDenied()
        return self.draft_key


class OrderResult(ToolPayload):
    side: Side
    quantity: Quantity
    filled_quantity: int = Field(ge=0)
    remaining_quantity: int = Field(ge=0)
    status: Literal["OPEN", "PARTIAL", "FILLED", "UNCONFIRMED"]

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        total = self.filled_quantity + self.remaining_quantity
        if total > self.quantity:
            raise ValueError("Invalid order counts")
        if total < self.quantity:
            expected = "UNCONFIRMED"
        elif self.filled_quantity == self.quantity:
            expected = "FILLED"
        else:
            expected = "PARTIAL" if self.filled_quantity else "OPEN"
        if self.status != expected:
            raise ValueError("Invalid order status")
        return self


class CapacityResult(ToolPayload):
    available_amount: str = Field(pattern=r"^(0|[1-9][0-9]*)$")
    available_quantity: str = Field(pattern=r"^(0|[1-9][0-9]*)$")
    reference_price: Won
    fetched_at: Timestamp = Field(strict=False)


class DraftResult(ToolPayload):
    draft: Draft


class TradingPort(Protocol):
    """Per-user adapter. Return Spring mappings, translating transport errors at the edge."""

    @property
    def binding(self) -> AccountBinding: ...

    async def get_order(self, number: str) -> Mapping[str, object] | None:
        """One history row including its parent accountId."""
        ...

    async def check_order(self, terms: dict[str, str]) -> Mapping[str, object] | None: ...

    async def create_draft(self, body: dict[str, str], *, key: str) -> Mapping[str, object]: ...


def trading_executor(
    scope: TradingScope, port: TradingPort, *, timeout_seconds: float = 3.0
) -> ScopedToolExecutor:
    """Bind all terms on the server. Each exposed tool accepts only an empty object."""
    request = scope.request
    registry = ToolRegistry(trading_request=request)

    def authorize() -> None:
        if port.binding != scope.binding:
            raise ToolAccessDenied()

    def verify(raw: Mapping[str, object], **expected: str | None) -> None:
        if (
            not isinstance(raw, Mapping)
            or raw.get("accountId") != scope.binding.account_id
            or raw.get("symbol") != request.context.symbol
            or any(raw.get(k) != v for k, v in expected.items())
        ):
            raise ToolOutputError()

    async def get_order(_: ToolPayload) -> OrderResult:
        authorize()
        number = scope.order_number
        if number is None:
            raise ToolAccessDenied()
        raw = await port.get_order(number)
        if raw is None:
            raise ToolNoData()
        verify(raw, orderNumber=number)
        return OrderResult.model_validate(
            {
                k: raw.get(k)
                for k in ("side", "quantity", "filledQuantity", "remainingQuantity", "status")
            }
        )

    async def check_order(_: ToolPayload) -> CapacityResult:
        authorize()
        terms = draft_body(request)
        terms.pop("quantity")
        raw = await port.check_order(terms)
        if raw is None:
            raise ToolNoData()
        verify(raw, side=request.side, orderType=request.order_type, limitPrice=request.limit_price)
        return CapacityResult.model_validate(
            {
                k: raw.get(k)
                for k in ("availableAmount", "availableQuantity", "referencePrice", "fetchedAt")
            }
        )

    async def create_draft(_: ToolPayload) -> DraftResult:
        authorize()
        body = draft_body(request)
        key = scope.claim_draft()
        raw = await port.create_draft(body, key=str(key))
        verify(raw)
        try:
            return DraftResult(draft=parse_draft(request, raw))
        except ValueError as exc:
            raise ToolOutputError() from exc

    for enabled, name, description, handler, output in (
        (
            scope.order_number is not None,
            ToolName.GET_ORDER,
            "지정된 모의주문 조회",
            get_order,
            OrderResult,
        ),
        (
            request.input_prompt() is None,
            ToolName.CHECK_ORDER,
            "모의 주문 가능 금액과 수량 조회",
            check_order,
            CapacityResult,
        ),
        (
            scope.draft_key is not None,
            ToolName.CREATE_DRAFT,
            "확인된 조건의 모의주문 초안 생성",
            create_draft,
            DraftResult,
        ),
    ):
        if enabled:
            registry.register(
                Tool(
                    name=name,
                    description=description,
                    input_type=ToolPayload,
                    output_type=output,
                    handler=handler,
                    timeout_seconds=timeout_seconds,
                )
            )
    return ScopedToolExecutor(registry, AgentRole.TRADING, request.context.run_id)
