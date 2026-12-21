import asyncio
import socket

import pytest
from pydantic import ValidationError

from imhear_agent.schemas import DecisionRequest, TradingRequest
from imhear_agent.workflows.agent import merge_analyses

from .scenarios import analysis, trading


def test_network_blocked():
    with pytest.raises(AssertionError, match="Network access"):
        socket.create_connection(("example.invalid", 443))


def test_asyncio_self_pipe():
    async def wake_loop():
        loop = asyncio.get_running_loop()
        ready = loop.create_future()
        loop.call_soon_threadsafe(ready.set_result, True)
        return await asyncio.wait_for(ready, timeout=2)

    assert asyncio.run(wake_loop())
    with socket.socket() as sock, pytest.raises(AssertionError, match="Network access"):
        sock.connect(("127.0.0.1", 8080))


@pytest.mark.parametrize("address", [("127.0.0.1", 8080), ("127.0.0.1", 3306), ("192.0.2.1", 443)])
@pytest.mark.parametrize("method", ["connect", "connect_ex"])
def test_direct_tcp_blocked(address, method):
    with socket.socket() as sock, pytest.raises(AssertionError, match="Network access"):
        getattr(sock, method)(address)


def test_udp_blocked():
    with socket.socket(type=socket.SOCK_DGRAM) as sock:
        with pytest.raises(AssertionError, match="Network access"):
            sock.sendto(b"test", ("127.0.0.1", 53))


def test_normal_handoff(agent_context, decision_request):
    assert agent_context.quote.status == "sample"
    assert decision_request.market.result.facts[0].value == agent_context.quote.price
    assert (
        merge_analyses(agent_context, market=decision_request.market, news=decision_request.news)
        == decision_request
    )


@pytest.mark.parametrize(("case", "value"), [("up", "2.0"), ("down", "-2.0"), ("flat", "0")])
def test_direction(case, value):
    fact = analysis(case).market.result.facts[1]
    assert (fact.name, fact.value, fact.unit) == ("change_rate", value, "%")


@pytest.mark.parametrize("case", ["stale", "unverified", "failed", "insufficient"])
def test_unavailable_market(case):
    data = analysis(case)
    assert data.market.result is None
    if case in {"stale", "unverified"}:
        assert data.context.quote.status == case
    else:
        assert data.context.quote is None
    if case == "failed":
        assert data.market.error.code == "QUOTE_FAILED"
    else:
        assert data.market.status == "INSUFFICIENT_EVIDENCE"


def test_conflicting_evidence():
    data = analysis("up", "negative")
    assert "상승" in data.market.result.interpretation
    claim = data.news.result.claims[0]
    assert "해지" in claim.claim
    assert claim.evidence[0].document_id == "doc-2"
    assert claim.evidence[0].source == "fixture"
    assert analysis().news.result.claims[0].evidence[0].document_id == "doc-1"


def test_no_documents_is_distinct_from_failure():
    empty, failed = analysis(news="empty").news, analysis(news="failed").news
    assert empty.status == "NO_DATA" and empty.error is None
    assert failed.status == "FAILED" and failed.error.code == "SEARCH_FAILED"


def test_account_projection(trading_request):
    account = trading_request.account
    assert account.held_quantity == 3 and account.orderable_amount == "100000.00"
    assert trading("denied").account is None
    assert trading("missing_side").side is None
    assert trading("missing_quantity").quantity is None


def test_missing_and_mismatched_data(decision_request, trading_request):
    data = decision_request.model_dump()
    data["news"]["result"]["claims"][0].pop("evidence")
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(data)
    broken = decision_request.market.model_copy(update={"run_id": "different"})
    with pytest.raises(ValidationError):
        merge_analyses(decision_request.context, market=broken, news=decision_request.news)
    data = trading_request.model_dump()
    data["account"]["symbol"] = "000000"
    with pytest.raises(ValidationError):
        TradingRequest.model_validate(data)
