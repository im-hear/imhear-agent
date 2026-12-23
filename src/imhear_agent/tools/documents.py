"""Search only the trusted symbol and cutoff, never model-selected identifiers."""

import httpx
import psycopg
from pydantic import Field

from imhear_agent.clients.documents import Hit, Search, SourceFilter, search, sources_for
from imhear_agent.schemas import AgentContext
from imhear_agent.schemas.common import AgentRole

from .contracts import Tool, ToolExecutionError, ToolName, ToolNoData, ToolPayload
from .executor import ScopedToolExecutor
from .registry import ToolRegistry


class DocumentQuery(ToolPayload):
    days: int = Field(default=30, ge=1, le=366)
    source: SourceFilter | None = None
    limit: int = Field(default=4, ge=1, le=5)


class Matches(ToolPayload):
    hits: list[Hit] = Field(min_length=1, max_length=5)


def news_executor(context: AgentContext, lookup=search):
    async def handle(data: DocumentQuery):
        request = Search(
            query=context.request.query,
            symbol=context.symbol,
            cutoff=context.cutoff_at,
            **data.model_dump(),
        )
        try:
            hits = await lookup(request)
        except (httpx.HTTPError, psycopg.Error, ValueError, KeyError, TypeError, OSError) as exc:
            raise ToolExecutionError from exc
        if not hits:
            raise ToolNoData
        if len(hits) > request.limit or any(
            hit.symbol != context.symbol
            or hit.source not in sources_for(data.source)
            or hit.collected_at > context.cutoff_at
            or (hit.published_at and hit.published_at > context.cutoff_at)
            for hit in hits
        ):
            raise ToolExecutionError
        return Matches(hits=hits)

    registry = ToolRegistry()
    registry.register(
        Tool(
            name=ToolName.SEARCH_DOCUMENTS,
            description="선택 종목 뉴스·공시 검색",
            input_type=DocumentQuery,
            output_type=Matches,
            handler=handle,
            timeout_seconds=9,
        )
    )
    return ScopedToolExecutor(registry, AgentRole.NEWS, context.run_id)
