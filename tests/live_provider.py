"""Explicit opt-in only. Run with pytest -s tests/live_provider.py after configuring the key."""

import asyncio
import os

import pytest

from imhear_agent.clients.llm import LLMRequest, Message, ToolDefinition
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas.common import Contract


class Label(Contract):
    title: str


@pytest.mark.skipif(not os.getenv("LLM_API_KEY"), reason="LLM_API_KEY is not configured")
def test_live_provider():
    async def exercise():
        async with ChatCompletionsClient(LLMSettings.from_env()) as client:
            text = await client.generate(
                LLMRequest(
                    messages=(
                        Message(
                            role="user",
                            content='따옴표 안의 문자열만 출력하세요. 따옴표는 빼세요. "OK"',
                        ),
                    )
                )
            )
            assert text.message.content.strip() == "OK"
            structured = await client.generate_structured(
                LLMRequest(
                    messages=(Message(role="user", content="title에 모의문서 를 그대로 넣으세요."),)
                ),
                schema=Label,
            )
            assert structured.result.title == "모의문서"
            tool = ToolDefinition(
                name="search_documents",
                description="모의 문서 검색",
                parameters={
                    "type": "object",
                    "properties": {"title": {"type": "string"}},
                    "required": ["title"],
                    "additionalProperties": False,
                },
            )
            completion = await client.generate(
                LLMRequest(
                    messages=(
                        Message(
                            role="user",
                            content="search_documents를 title=모의문서 로 한 번 호출하세요.",
                        ),
                    ),
                    tools=(tool,),
                )
            )
            (call,) = completion.message.tool_calls
            assert call.name == tool.name and call.arguments == {"title": "모의문서"}
            for reply in (text, structured, completion):
                print(reply.model, reply.latency_ms, reply.usage)

    asyncio.run(exercise())
