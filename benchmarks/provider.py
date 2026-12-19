"""Local Chat Completions protocol cost, excluding network and inference."""

import asyncio
import json
from statistics import median
from time import perf_counter_ns

import httpx

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas.common import Contract


class Summary(Contract):
    title: str


async def main():
    calls = 0

    def respond(request):
        nonlocal calls
        calls += 1
        structured = "response_format" in json.loads(request.content)
        content = '{"title":"예시"}' if structured else "예시"
        return httpx.Response(
            200,
            json={
                "model": "offline",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "choices": [
                    {"finish_reason": "stop", "message": {"role": "assistant", "content": content}}
                ],
            },
        )

    request = LLMRequest(messages=(Message(role="user", content="제목을 알려주세요."),))
    async with ChatCompletionsClient(
        LLMSettings(api_key="fixture"), transport=httpx.MockTransport(respond)
    ) as client:
        print("mode p50_us p95_us")
        for mode in ("text", "structured"):
            for _ in range(3):
                calls = 0
                times = []
                for index in range(1100):
                    start = perf_counter_ns()
                    if mode == "text":
                        reply = await client.generate(request)
                        title = reply.message.content
                    else:
                        reply = await client.generate_structured(request, schema=Summary)
                        title = reply.result.title
                    elapsed = (perf_counter_ns() - start) / 1000
                    if title != "예시" or reply.usage.output_tokens != 5 or calls != index + 1:
                        raise RuntimeError("Unexpected result or duplicated call")
                    if index >= 100:
                        times.append(elapsed)
                print(mode, f"{median(times):.1f}", f"{sorted(times)[949]:.1f}")


if __name__ == "__main__":
    asyncio.run(main())
