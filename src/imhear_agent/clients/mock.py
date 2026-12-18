"""Offline scripted model. Use only with synthetic test inputs."""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass

from .llm import LLMClient, LLMError, LLMRequest, LLMResponse

type Reply = LLMResponse | dict | str | LLMError | TimeoutError


@dataclass(frozen=True, repr=False)
class RecordedCall:
    request: LLMRequest
    output_schema: dict | None


class MockLLMClient(LLMClient):
    """Each invocation consumes one reply, including failed invocations."""

    def __init__(self, *replies: Reply) -> None:
        self._replies = deque(replies)
        self.calls: list[RecordedCall] = []

    async def _generate(
        self, request: LLMRequest, *, output_schema: dict | None
    ) -> LLMResponse | dict | str:
        self.calls.append(RecordedCall(request.model_copy(deep=True), deepcopy(output_schema)))
        if not self._replies:
            raise AssertionError("Unexpected LLM call: no mock replies left")
        reply = self._replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply
