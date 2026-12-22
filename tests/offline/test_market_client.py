import asyncio

import httpx
import pytest
from pydantic import ValidationError

from imhear_agent.clients.market import (
    InvalidMarketQuery,
    InvalidQuote,
    MarketError,
    MarketSettings,
    SpringMarketClient,
)
from imhear_agent.schemas import QuoteSnapshot

SETTINGS = MarketSettings(base_url="https://example.invalid/backend")


def fetch(handler, symbol="005930", settings=SETTINGS):
    async def invoke():
        async with SpringMarketClient(settings, transport=httpx.MockTransport(handler)) as client:
            return await client.get_quote(symbol)

    return asyncio.run(invoke())


def test_config(monkeypatch):
    monkeypatch.setenv("SPRING_MARKET_BASE_URL", "http://localhost:8080")
    monkeypatch.setenv("SPRING_MARKET_TIMEOUT_SECONDS", "2.5")
    assert MarketSettings.from_env().timeout_seconds == 2.5
    for url in ("file:///tmp", "http://user:pass@localhost", "https://x.org?token=x"):
        with pytest.raises(ValidationError):
            MarketSettings(base_url=url)
    monkeypatch.setenv("SPRING_MARKET_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValidationError):
        MarketSettings.from_env()


@pytest.mark.parametrize("status", ["fresh", "stale", "unverified", "sample"])
def test_snapshot(quote_json, status):
    quote_json.update(status=status)
    if status == "unverified":
        quote_json.update(source="kis-rest-price", asOf=None, sourceEventId=None, orderKey=None)
    if status == "sample":
        quote_json.update(dataset="replay-test", sample=True)

    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == "https://example.invalid/backend/api/v1/quotes/005930"
        assert "authorization" not in request.headers
        return httpx.Response(200, json=quote_json)

    quote = fetch(respond)
    assert type(quote) is QuoteSnapshot
    assert quote.price == "123456789012" and quote.symbol == "005930"
    assert quote.status == status and quote.quote_snapshot_id == quote_json["eventId"]
    assert quote.source == quote_json["source"] and quote.dataset == quote_json["dataset"]
    assert quote.received_at.isoformat() == "2026-12-10T01:59:01+00:00"
    assert quote.model_dump(mode="json")["asOf"] == quote_json["asOf"]


@pytest.mark.parametrize("symbol", ["12345", "１２３４５６", "005930/..", "005930 ", 5930])
def test_symbol_rejected_before_io(symbol):
    with pytest.raises(InvalidMarketQuery):
        fetch(lambda _: pytest.fail("No I/O expected"), symbol)


@pytest.mark.parametrize(
    "change",
    [
        {"symbol": "000001"},
        {"price": 75000},
        {"price": "0"},
        {"price": "-1"},
        {"price": " 10"},
        {"price": "1234567890123"},
        {"currency": "USD"},
        {"source": " "},
        {"eventId": "bad"},
        {"schemaVersion": 2},
        {"schemaVersion": True},
        {"asOf": None},
        {"asOf": "2026-12-10T01:59:00"},
        {"status": "future"},
        {"status": "unverified"},
        {"sample": True},
        {"status": "sample"},
        {"dataset": "replay-test"},
        {"receivedAt": 1234},
        {"source": "kis-rest-price"},
    ],
)
def test_untrusted_data(quote_json, change):
    with pytest.raises(InvalidQuote):
        fetch(lambda req: httpx.Response(200, json={**quote_json, **change}))


def test_missing_quote_requires_known_code():
    assert fetch(lambda _: httpx.Response(404, json={"code": "QUOTE_NOT_FOUND"})) is None
    with pytest.raises(MarketError):
        fetch(lambda _: httpx.Response(404, json={"code": "WRONG_ROUTE"}))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, InvalidMarketQuery),
        (503, MarketError),
        (302, MarketError),
        (504, TimeoutError),
        (200, InvalidQuote),
        (404, InvalidQuote),
    ],
)
def test_service_failure(status, error):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, text="internal", headers={"location": "https://else.invalid"})

    with pytest.raises(error):
        fetch(respond)
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout, TimeoutError),
        (httpx.ConnectError, MarketError),
        (asyncio.CancelledError, asyncio.CancelledError),
    ],
)
def test_transport(failure, error):
    def respond(request):
        raise failure("private")

    with pytest.raises(error):
        fetch(respond)


def test_deadline():
    async def hang(request):
        await asyncio.Event().wait()

    with pytest.raises(TimeoutError):
        fetch(hang, settings=MarketSettings(base_url="http://localhost", timeout_seconds=0.01))


def test_required_fields_and_size(quote_json):
    for field in ("eventId", "price", "asOf", "receivedAt", "status", "symbol", "source"):
        body = quote_json.copy()
        del body[field]
        with pytest.raises(InvalidQuote):
            fetch(lambda req, data=body: httpx.Response(200, json=data))
    with pytest.raises(InvalidQuote):
        fetch(lambda req: httpx.Response(200, json={**quote_json, "extra": "a" * 65536}))


@pytest.mark.parametrize("status", ["MISSING", "INVALID", "UNAVAILABLE", "NOT_APPLICABLE", None])
def test_missing_change_keeps_quote(quote_json, status):
    quote_json["previousCloseStatus"] = status
    quote = fetch(lambda _: httpx.Response(200, json=quote_json))
    assert quote.previous_close_status == status and quote.change_rate is None
    quote_json["changeAmount"] = "0"
    with pytest.raises(InvalidQuote):
        fetch(lambda _: httpx.Response(200, json=quote_json))


@pytest.mark.parametrize(
    "price,amount,rate,direction",
    [
        ("20001", "1", "0.01", "UP"),
        ("19999", "-1", "-0.01", "DOWN"),
        ("20000", "0", "0.00", "FLAT"),
    ],
)
def test_change_half_up_and_kst(quote_json, price, amount, rate, direction):
    quote_json.update(
        price=price,
        asOf="2026-12-09T15:00:00Z",
        previousCloseStatus="AVAILABLE",
        previousClose="20000",
        previousCloseDate="2026-12-09",
        changeAmount=amount,
        changeRate=rate,
        direction=direction,
    )
    quote = fetch(lambda _: httpx.Response(200, json=quote_json))
    assert (quote.change_amount, quote.change_rate, quote.direction) == (amount, rate, direction)
    for bad in (
        {"previousClose": "0"},
        {"changeRate": "10.00"},
        {"direction": None},
        {"previousCloseDate": "2026-12-10"},
        {"changeAmount": 1},
    ):
        with pytest.raises(InvalidQuote):
            fetch(lambda _, bad=bad: httpx.Response(200, json={**quote_json, **bad}))
