import asyncio
from unittest.mock import AsyncMock

import pytest

from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.documents import news_executor
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.workflows.intake import Question, build_context, classify


def context():
    q = Question(query="삼성전자 공시")
    return build_context(q, classify(q))


def invoke(executor, **args):
    return asyncio.run(executor.run({"name": "search_documents", "arguments": args}))


def test_search_scoped_and_empty():
    lookup = AsyncMock(return_value=[])
    ctx = context()
    executor = news_executor(ctx, lookup)
    assert invoke(executor, source="opendart").status == "NO_DATA"
    request = lookup.call_args.args[0]
    assert request.symbol == "005930" and request.cutoff == ctx.cutoff_at
    other = ScopedToolExecutor(executor.registry, AgentRole.MARKET, ctx.run_id)
    assert invoke(other).status == "BLOCKED"
    lookup.assert_awaited_once()


@pytest.mark.parametrize("args", [{"symbol": "000660"}, {"limit": 6}, {"days": 0}, {"limit": True}])
def test_reject_untrusted_scope(args):
    lookup = AsyncMock()
    assert invoke(news_executor(context(), lookup), **args).status == "FAILED"
    lookup.assert_not_called()


def test_failure_redaction():
    result = invoke(news_executor(context(), AsyncMock(side_effect=ValueError("private_token"))))
    assert result.status == "FAILED" and "private_token" not in result.model_dump_json()
