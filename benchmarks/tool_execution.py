"""Offline harness latency with no external I/O or log sink."""

import asyncio
import platform
from statistics import median
from time import perf_counter_ns

import pydantic

from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.contracts import Tool, ToolName, ToolPayload
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry


class Query(ToolPayload):
    keyword: str


class Result(ToolPayload):
    titles: list[str]


async def main() -> None:
    print(platform.system(), platform.machine(), platform.python_version(), pydantic.__version__)
    calls = 0
    expected = {"titles": ["모의 공시"] * 10}

    async def search(query: Query):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return expected

    registry = ToolRegistry()
    registry.register(
        Tool(
            name=ToolName.SEARCH_DOCUMENTS,
            description="모의 검색",
            input_type=Query,
            output_type=Result,
            handler=search,
            timeout_seconds=1,
        )
    )
    request = {"name": "search_documents", "arguments": {"keyword": "공시"}}

    async def one(executor):
        start = perf_counter_ns()
        outcome = await executor.run(request)
        duration = (perf_counter_ns() - start) / 1000
        if outcome.run_id != executor.run_id or outcome.result != expected:
            raise RuntimeError("Unexpected scope or result")
        return duration

    for concurrency in (1, 10):
        executors = [
            ScopedToolExecutor(registry, AgentRole.NEWS, f"mock-{i}") for i in range(concurrency)
        ]
        for repeat in range(3):
            times = []
            calls = 0
            for batch in range(10 + 1000 // concurrency):
                sample = await asyncio.gather(*(one(e) for e in executors))
                if batch >= 10:
                    times.extend(sample)
            if calls != 1000 + 10 * concurrency:
                raise RuntimeError("Expected exactly one dispatch per request")
            print(
                concurrency,
                repeat + 1,
                len(times),
                f"p50/p95 us {median(times):.1f}/{sorted(times)[949]:.1f}",
            )


if __name__ == "__main__":
    asyncio.run(main())
