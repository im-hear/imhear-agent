"""Provider-independent model messages, validation and error handling."""

import asyncio
import logging
from abc import ABC, abstractmethod
from enum import StrEnum
from functools import wraps
from time import perf_counter
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Annotated, Literal, Self, final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator

from imhear_agent.schemas.common import Contract, Text

Count = Annotated[int, Field(strict=True, ge=0)]


Identifier = Annotated[str, Field(pattern=r"^\S+$")]


class ToolDefinition(Contract):
    model_config = ConfigDict(str_strip_whitespace=False)
    name: Identifier
    description: Annotated[str, Field(pattern=r"\S")]
    parameters: dict[str, JsonValue]


class ToolCall(Contract):
    model_config = ConfigDict(str_strip_whitespace=False)
    id: Identifier
    name: Identifier
    arguments: dict[str, JsonValue] = Field(repr=False)


class Message(Contract):
    # Keep whitespace inside user text, code and JSON payloads intact.
    model_config = ConfigDict(str_strip_whitespace=False)
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = Field(default=None, repr=False)
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: Identifier | None = None

    @model_validator(mode="after")
    def check_role(self) -> Self:
        if self.tool_calls:
            if self.role != "assistant":
                raise ValueError("Only assistant messages may contain tool calls")
            if len({call.id for call in self.tool_calls}) != len(self.tool_calls):
                raise ValueError("Duplicate tool call ID")
        elif not self.content or not self.content.strip():
            raise ValueError("Message content is required")
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("Only tool results require a tool call ID")
        return self


class LLMRequest(Contract):
    messages: tuple[Message, ...] = Field(min_length=1, repr=False)
    tools: tuple[ToolDefinition, ...] = ()
    model: Text | None = None

    @model_validator(mode="after")
    def check_history(self) -> Self:
        if len({tool.name for tool in self.tools}) != len(self.tools):
            raise ValueError("Duplicate tool definition")
        seen: set[str] = set()
        pending: set[str] = set()
        for index, message in enumerate(self.messages):
            if message.role == "system" and index != 0:
                raise ValueError("System message must come first")
            if message.role == "tool":
                if message.tool_call_id not in pending:
                    raise ValueError("Unmatched tool result")
                pending.remove(message.tool_call_id)
            elif pending:
                raise ValueError("Missing tool result")
            for call in message.tool_calls:
                if call.id in seen:
                    raise ValueError("Reused tool call ID")
                seen.add(call.id)
                pending.add(call.id)
        if pending:
            raise ValueError("Missing tool result")
        return self


class TokenUsage(Contract):
    input_tokens: Count
    output_tokens: Count


class Metadata(Contract):
    model: Text
    usage: TokenUsage | None = None
    latency_ms: Count | None = None


class LLMResponse(Metadata):
    message: Message

    @model_validator(mode="after")
    def check_assistant(self) -> Self:
        if self.message.role != "assistant":
            raise ValueError("Expected assistant message")
        return self


class StructuredResponse[T: BaseModel](Metadata):
    result: T = Field(repr=False)


class LLMErrorCode(StrEnum):
    TIMEOUT = "LLM_TIMEOUT"
    UNAVAILABLE = "LLM_UNAVAILABLE"
    FAILED = "LLM_FAILED"
    INVALID_RESPONSE = "INVALID_LLM_RESPONSE"


class LLMError(Exception):
    """Only safe codes cross the client boundary. No implicit retries."""

    def __init__(self, code: LLMErrorCode) -> None:
        self.code = LLMErrorCode(code)
        self.retryable = self.code in {LLMErrorCode.TIMEOUT, LLMErrorCode.UNAVAILABLE}
        super().__init__(self.code.value)


logger = logging.getLogger(__name__)


def _trace_call(method):
    """Observe the final validated outcome, including schema and allowlist failures."""

    @wraps(method)
    async def traced(self, *args, **kwargs):
        if not logger.isEnabledFor(logging.INFO):
            return await method(self, *args, **kwargs)
        started = perf_counter()
        status = "ERROR"
        usage = None
        try:
            reply = await method(self, *args, **kwargs)
            usage = reply.usage
            status = "SUCCESS"
            return reply
        except LLMError as exc:
            status = exc.code.value
            raise
        except asyncio.CancelledError:
            status = "STOPPED"
            raise
        finally:
            logger.info(
                "llm_call client=%s status=%s durationMs=%.2f inputTokens=%s outputTokens=%s",
                type(self).__name__,
                status,
                (perf_counter() - started) * 1000,
                usage.input_tokens if usage else None,
                usage.output_tokens if usage else None,
            )

    return traced


class LLMClient(ABC):
    @abstractmethod
    async def _generate(
        self, request: LLMRequest, *, output_schema: dict | None
    ) -> LLMResponse | dict | str:
        """Return a normalized envelope. Adapters map expected failures to LLMError."""
        ...

    @final
    @_trace_call
    async def generate(self, request: LLMRequest) -> LLMResponse:
        return await self._validated(request, output_schema=None)

    @final
    @_trace_call
    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, *, schema: type[T]
    ) -> StructuredResponse[T]:
        response = await self._validated(request, output_schema=schema.model_json_schema())
        content = response.message.content
        if content is None:
            raise LLMError(LLMErrorCode.INVALID_RESPONSE)
        try:
            result = schema.model_validate_json(content, strict=True)
        except ValidationError:
            raise LLMError(LLMErrorCode.INVALID_RESPONSE) from None
        return StructuredResponse(
            result=result,
            model=response.model,
            usage=response.usage,
            latency_ms=response.latency_ms,
        )

    async def _validated(self, request: LLMRequest, *, output_schema: dict | None) -> LLMResponse:
        request = LLMRequest.model_validate(request)
        try:
            raw = await self._generate(request, output_schema=output_schema)
            response = (
                LLMResponse.model_validate_json(raw)
                if isinstance(raw, str)
                else LLMResponse.model_validate(raw)
            )
        except TimeoutError:
            raise LLMError(LLMErrorCode.TIMEOUT) from None
        except ValidationError:
            raise LLMError(LLMErrorCode.INVALID_RESPONSE) from None
        allowed = {tool.name for tool in request.tools}
        prior = {call.id for msg in request.messages for call in msg.tool_calls}
        for call in response.message.tool_calls:
            if output_schema is not None or call.name not in allowed or call.id in prior:
                raise LLMError(LLMErrorCode.INVALID_RESPONSE)
        return response
