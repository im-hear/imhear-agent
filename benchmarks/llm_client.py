"""Measure local response validation and mock call recording without network access."""

import asyncio
from statistics import median
from time import perf_counter_ns

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas.common import Contract


class Summary(Contract):
    summary: str


async def measure(structured: bool) -> None:
    request = LLMRequest(messages=(Message(role="user", content="예시 요약"),))
    content = '{"summary":"요약"}' if structured else "요약"
    reply = {"model": "fixture", "message": {"role": "assistant", "content": content}}
    client = MockLLMClient(*([reply] * 1100))
    timings = []
    for index in range(1100):
        start = perf_counter_ns()
        if structured:
            response = await client.generate_structured(request, schema=Summary)
            value = response.result.summary
        else:
            value = (await client.generate(request)).message.content
        elapsed = (perf_counter_ns() - start) / 1000
        if value != "요약":
            raise RuntimeError("Unexpected mock result")
        if index >= 100:
            timings.append(elapsed)
    print(
        "structured" if structured else "text",
        f"{median(timings):.1f}",
        f"{sorted(timings)[949]:.1f}",
    )


async def main() -> None:
    print("mode p50_us p95_us")
    for structured in (False, True):
        for _ in range(3):
            await measure(structured)


if __name__ == "__main__":
    asyncio.run(main())
