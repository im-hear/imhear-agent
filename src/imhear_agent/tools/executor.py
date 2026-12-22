"""One bounded invocation. No retries, provider messages or raw arguments in logs."""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from time import perf_counter

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError, to_json

from imhear_agent.schemas.common import AgentError, AgentRole

from .contracts import (
    Tool,
    ToolAccessDenied,
    ToolExecutionError,
    ToolInputError,
    ToolName,
    ToolNoData,
    ToolOutputError,
    ToolRequest,
    ToolResult,
)
from .registry import ToolRegistry

logger = logging.getLogger(__name__)


class ToolCallError(Exception):
    """Carry a validated failure through the mapping-based Agent port."""

    def __init__(self, outcome: ToolResult) -> None:
        self.outcome = outcome
        super().__init__(outcome.status)


@dataclass(frozen=True, slots=True)
class ScopedToolExecutor:
    registry: ToolRegistry
    role: AgentRole
    run_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.role, AgentRole) or not self.run_id or not self.run_id.isprintable():
            raise ValueError("Invalid trusted execution scope")
        bound = self.registry.trading_request
        if bound is not None and bound.context.run_id != self.run_id:
            raise ValueError("Trading registry belongs to another run")

    async def execute(self, *, name: str, arguments: Mapping[str, object]) -> Mapping[str, object]:
        outcome = await self.run({"name": name, "arguments": arguments})
        if outcome.result is None:
            raise ToolCallError(outcome)
        return outcome.result

    async def run(self, request: ToolRequest | Mapping[str, object]) -> ToolResult:
        start = perf_counter()
        name = "<unknown>"
        status = "ERROR"
        code = None
        try:
            try:
                call = ToolRequest.model_validate(request)
                tool = self.registry.get(call.name, role=self.role)
            except ValidationError:
                outcome = self._failure("INVALID_TOOL_INPUT")
            except KeyError:
                outcome = self._failure("TOOL_NOT_FOUND")
            except PermissionError:
                name = ToolName(call.name).value
                outcome = self._failure("TOOL_FORBIDDEN")
            else:
                name = tool.name.value
                outcome = await self._invoke(tool, call)
            status = outcome.status
            code = outcome.error.code if outcome.error else None
            return outcome
        except asyncio.CancelledError:
            status = "STOPPED"
            raise
        finally:
            logger.log(
                logging.ERROR if status == "ERROR" else logging.INFO,
                "tool_call runId=%s tool=%s durationMs=%.3f status=%s code=%s",
                self.run_id,
                name,
                (perf_counter() - start) * 1000,
                status,
                code,
            )

    async def _invoke(self, tool: Tool, call: ToolRequest) -> ToolResult:
        try:
            # The provider already decoded the JSON. Restore JSON validation semantics
            # so strict fields such as Decimal and StrEnum accept their wire values.
            payload = tool.input_type.model_validate_json(
                to_json(call.arguments), by_alias=True, by_name=False
            )
        except (PydanticSerializationError, ValidationError):
            return self._failure("INVALID_TOOL_INPUT")

        try:
            async with asyncio.timeout(tool.timeout_seconds):
                raw = await tool.handler(payload)
            output = tool.output_type.model_validate(raw)
            return ToolResult(
                run_id=self.run_id, status="SUCCESS", result=output.model_dump(mode="json")
            )
        except TimeoutError:
            code = "TOOL_TIMEOUT"
        except ToolAccessDenied:
            return self._failure("TOOL_FORBIDDEN")
        except ToolNoData:
            if tool.name != ToolName.CREATE_DRAFT:
                return ToolResult(run_id=self.run_id, status="NO_DATA")
            code = "DRAFT_OUTCOME_UNKNOWN"
        except ToolInputError:
            code = "INVALID_TOOL_INPUT"
        except ToolOutputError:
            code = "INVALID_TOOL_OUTPUT"
        except ToolExecutionError:
            code = "TOOL_FAILED"
        except (ValidationError, PydanticSerializationError):
            code = "INVALID_TOOL_OUTPUT"
        # Once dispatched, a failed draft response cannot prove the write failed.
        if tool.name == ToolName.CREATE_DRAFT:
            code = "DRAFT_OUTCOME_UNKNOWN"
        return self._failure(code)

    def _failure(self, code: str) -> ToolResult:
        return ToolResult(
            run_id=self.run_id,
            status="BLOCKED" if code == "TOOL_FORBIDDEN" else "FAILED",
            error=AgentError(
                code=code,
                detail="초안 생성 결과를 확인해야 합니다."
                if code == "DRAFT_OUTCOME_UNKNOWN"
                else "도구 요청을 완료할 수 없습니다.",
                retryable=False,
            ),
        )
