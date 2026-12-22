"""Use the published JSON examples as producer and consumer fixtures."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from imhear_agent.clients.drafts import draft_body, parse_draft
from imhear_agent.schemas import (
    AgentContext,
    AgentRequest,
    DecisionRequest,
    DecisionResponse,
    Draft,
    MarketResponse,
    NewsResponse,
    TradingRequest,
    TradingResponse,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


@pytest.fixture
def handoff():
    return json.loads((EXAMPLES / "agent-handoff.json").read_text(encoding="utf-8"))


@pytest.fixture
def results():
    return json.loads((EXAMPLES / "agent-results.json").read_text(encoding="utf-8"))


def test_examples_round_trip(handoff, results):
    for schema, example in [
        (AgentRequest, handoff["context"]["request"]),
        (AgentContext, handoff["context"]),
        (MarketResponse, handoff["market"]),
        (NewsResponse, handoff["news"]),
        (DecisionRequest, handoff),
        (DecisionResponse, results["decision"]),
        (TradingRequest, results["tradingRequest"]),
        (TradingResponse, results["tradingResponse"]),
        (NewsResponse, results["failure"]),
    ]:
        model = schema.model_validate_json(json.dumps(example))
        assert json.loads(model.model_dump_json(exclude_none=True)) == example


@pytest.mark.parametrize(
    "key", ["runId", "contextVersion", "symbol", "cutoffAt", "intent", "request"]
)
def test_required_context(handoff, key):
    del handoff["context"][key]
    with pytest.raises(ValidationError):
        AgentContext.model_validate(handoff["context"])


@pytest.mark.parametrize(
    "data",
    [
        {"query": "  "},
        {"query": "조회", "userId": "x"},
        {"query": "조회", "account": {}},
        {"query": "조회", "approved": True},
    ],
)
def test_untrusted_request(data):
    with pytest.raises(ValidationError):
        AgentRequest.model_validate(data)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("context.symbol", 5930),
        ("context.intent", "EXECUTE"),
        ("context.cutoffAt", "2026-12-10T12:00:00"),
        ("context.quote.symbol", "000660"),
        ("context.quote.price", 75000.0),
        ("context.quote.price", "0"),
        ("context.quote.asOf", None),
        ("context.quote.receivedAt", "2026-12-10T03:00:00Z"),
        ("market.contextVersion", "other"),
        ("market.result.facts", []),
        ("market.result.facts.0.asOf", "2026-12-11T00:00:00Z"),
        ("news.symbol", "000660"),
        ("news.runId", "other"),
        ("news.result.claims.0.evidence", []),
        ("news.result.claims.0.evidence.0.publishedAt", "2026-12-11T00:00:00Z"),
        ("news.result.claims.0.evidence.0.collectedAt", "2026-12-11T00:00:00Z"),
        ("news.result.claims.0.evidence.0.url", "file:///example"),
    ],
)
def test_invalid_handoff(handoff, path, value):
    *parents, key = path.split(".")
    target = handoff
    for part in parents:
        target = target[int(part) if part.isdigit() else part]
    target[key] = value
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(handoff)


def test_unverified_quote_preserves_unknown_time(handoff):
    context = handoff["context"]
    context["quote"].update(status="unverified", asOf=None)
    assert AgentContext.model_validate(context).quote.as_of is None


@pytest.mark.parametrize("status", ["NO_DATA", "INSUFFICIENT_EVIDENCE", "NEEDS_INPUT"])
def test_no_result_with_explanation(handoff, status):
    news = handoff["news"]
    del news["result"]
    news.update(status=status, message="확인할 자료가 없습니다.")
    assert DecisionRequest.model_validate(handoff).news.status == status


@pytest.mark.parametrize("status", ["BLOCKED", "FAILED", "PARTIAL", "STOPPED", "NO_DATA", "FILLED"])
def test_reject_contradictory_result(handoff, status):
    with pytest.raises(ValidationError):
        MarketResponse.model_validate({**handoff["market"], "status": status})


def test_partial_carries_verified_result_and_error(handoff, results):
    market = handoff["market"]
    market.update(status="PARTIAL", error=results["failure"]["error"])
    assert DecisionRequest.model_validate(handoff).market.error.code == "UPSTREAM_TIMEOUT"


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True, "1"])
def test_invalid_quantity(results, quantity):
    with pytest.raises(ValidationError):
        TradingRequest.model_validate({**results["tradingRequest"], "quantity": quantity})


def test_other_run_cannot_supply_decision(results):
    with pytest.raises(ValidationError):
        TradingRequest.model_validate(
            {**results["tradingRequest"], "decision": results["decision"]}
        )


@pytest.mark.parametrize(
    "change",
    [
        {"accountNumber": "not-allowed"},
        {"symbol": "000660"},
        {"orderableAmount": 0.1},
        {"heldQuantity": -1},
        {"asOf": "2026-12-11T00:00:00Z"},
    ],
)
def test_invalid_account_projection(results, change):
    request = results["tradingRequest"]
    request["account"].update(change)
    with pytest.raises(ValidationError):
        TradingRequest.model_validate(request)


@pytest.mark.parametrize(
    "change",
    [
        {"value": "75100"},
        {"unit": "USD"},
        {"source": "model"},
        {"sourceRef": "another"},
        {"asOf": "2026-12-10T09:00:00+09:00"},
    ],
)
def test_current_price_matches_snapshot(handoff, change):
    handoff["market"]["result"]["facts"][0].update(change)
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(handoff)


def test_no_epoch_timestamp(handoff):
    with pytest.raises(ValidationError):
        AgentContext.model_validate({**handoff["context"], "cutoffAt": 1800000000})


def test_draft_has_no_execution_fields(results):
    response = results["tradingResponse"]
    del response["message"]
    response.update(
        status="SUCCESS",
        result={"draftId": "draft-1", "side": "BUY", "quantity": 1, "orderType": "MARKET"},
    )
    assert TradingResponse.model_validate(response).result.draft_id == "draft-1"
    response["result"]["approved"] = True
    with pytest.raises(ValidationError):
        TradingResponse.model_validate(response)


@pytest.mark.parametrize(
    "value", ["0", "-1", "1.5", "01", " 1", "1 ", "1e3", "１", "1000000000000", 1, True]
)
def test_limit_price_is_canonical_won(results, value):
    with pytest.raises(ValidationError):
        TradingRequest.model_validate(
            {**results["tradingRequest"], "orderType": "LIMIT", "limitPrice": value}
        )


@pytest.mark.parametrize(
    "change",
    [
        {"quantity": 10**12},
        {"side": "HOLD"},
        {"orderType": "STOP"},
        {"orderType": "MARKET", "limitPrice": "70000"},
        {"accountId": "private"},
        {"accessToken": "secret"},
    ],
)
def test_invalid_order_terms(results, change):
    with pytest.raises(ValidationError):
        TradingRequest.model_validate({**results["tradingRequest"], **change})


@pytest.mark.parametrize(
    "terms",
    [
        {},
        {"orderType": "LIMIT"},
        {"orderType": "MARKET", "limitPrice": "1"},
        {"orderType": "LIMIT", "limitPrice": "0"},
    ],
)
def test_draft_requires_complete_terms(terms):
    with pytest.raises(ValidationError):
        Draft.model_validate({"draftId": "d", "side": "BUY", "quantity": 1, **terms})


def test_legacy_request_and_scoped_decision(results):
    raw = results["tradingRequest"]
    raw.pop("orderType", None)
    raw.pop("limitPrice", None)
    raw["quantity"] = 1
    assert TradingRequest.model_validate(raw).input_prompt()
    with pytest.raises(ValueError):
        draft_body(TradingRequest.model_validate(raw))
    decision = results["decision"]
    decision.update(runId=raw["context"]["runId"], contextVersion=raw["context"]["contextVersion"])
    raw.update(decision=decision)
    request = TradingRequest.model_validate(raw)
    assert request.decision == DecisionResponse.model_validate(decision)
    assert request.order_type is None and request.input_prompt()


@pytest.mark.parametrize(
    "terms", [{"orderType": "MARKET"}, {"orderType": "LIMIT", "limitPrice": "999999999999"}]
)
def test_spring_draft_projection(results, terms):
    request = TradingRequest.model_validate(
        {**results["tradingRequest"], "quantity": 999999999999, "side": "SELL", **terms}
    )
    assert request.input_prompt() is None
    body = draft_body(request)
    assert body == {"symbol": "005930", "quantity": "999999999999", "side": "SELL", **terms}
    data = {
        **body,
        "version": 1,
        "status": "DRAFT",
        "draftId": "draft-1",
        "accountId": "private",
        "estimatedAmount": "100",
    }
    draft = parse_draft(request, data)
    assert draft.model_dump(exclude_none=True) == {
        "draftId": "draft-1",
        "side": "SELL",
        "quantity": 999999999999,
        **terms,
    }
    for change in (
        {"draftId": ""},
        {"status": "EXECUTED"},
        {"version": True},
        {"symbol": "000000"},
        {"side": "BUY"},
        {"quantity": 999999999999},
        {"orderType": "STOP"},
        {"limitPrice": "3"},
    ):
        with pytest.raises(ValueError):
            parse_draft(request, {**data, **change})
