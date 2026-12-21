"""Exercise the #16–19 agent boundary with the #26 adapter and an in-process HTTP peer."""

import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas import AgentContext, NewsResponse
from imhear_agent.tools.contracts import Tool, ToolPayload
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry
from imhear_agent.workflows.agent import NewsAgent


class Lookup(ToolPayload):
    document_id: int


class Found(ToolPayload):
    title: str


class SampleNews(NewsAgent):
    tools: ScopedToolExecutor

    async def _run(self, request: AgentContext) -> NewsResponse:
        reply = await self.llm.generate(
            LLMRequest(
                messages=(Message(role="user", content="문서 1 조회"),),
                tools=self.tools.registry.definitions(self.role),
            )
        )
        (call,) = reply.message.tool_calls
        result = await self.tools.execute(name=call.name, arguments=call.arguments)
        assert result == {"title": "예시 공시"}
        return NewsResponse(
            run_id=request.run_id,
            context_version=request.context_version,
            symbol=request.symbol,
            status="INSUFFICIENT_EVIDENCE",
            message="제목만 확인했습니다.",
        )


@pytest.mark.parametrize("bad_input", [False, True])
def test_client_swap(agent_context, bad_input):
    handler = AsyncMock(return_value={"title": "예시 공시"})
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="search_documents",
            description="문서 검색",
            input_type=Lookup,
            output_type=Found,
            handler=handler,
            timeout_seconds=1,
        )
    )
    tools = ScopedToolExecutor(registry, SampleNews.role, agent_context.run_id)
    args = {"documentId": "bad" if bad_input else 1}
    call = {"name": "search_documents", "id": "lookup", "arguments": args}
    mock = MockLLMClient({"model": "sample", "message": {"role": "assistant", "toolCalls": [call]}})

    def respond(request):
        (spec,) = json.loads(request.content)["tools"]
        assert spec["function"]["parameters"]["required"] == ["documentId"]
        return httpx.Response(
            200,
            json={
                "model": "sample",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "lookup",
                                    "function": {
                                        "name": "search_documents",
                                        "arguments": json.dumps(args),
                                    },
                                }
                            ],
                        },
                    }
                ],
            },
        )

    async def run():
        baseline = await SampleNews(llm=mock, tools=tools).run(agent_context)
        handler.reset_mock()
        async with ChatCompletionsClient(
            LLMSettings(api_key="fixture"), transport=httpx.MockTransport(respond)
        ) as provider:
            response = await SampleNews(llm=provider, tools=tools).run(agent_context)
        assert response == baseline
        if bad_input:
            assert response.error.code == "INVALID_TOOL_INPUT"
            handler.assert_not_awaited()
        else:
            handler.assert_awaited_once_with(Lookup(document_id=1))

    asyncio.run(run())
