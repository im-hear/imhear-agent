"""Build independent, validated requests from the versioned synthetic examples."""

import json
from pathlib import Path

from imhear_agent.schemas import DecisionRequest, TradingRequest

EXAMPLES = Path(__file__).resolve().parents[2] / "docs" / "examples"


def analysis(market: str = "normal", news: str = "positive") -> DecisionRequest:
    data = json.loads((EXAMPLES / "agent-handoff.json").read_text(encoding="utf-8"))
    context = data["context"]
    quote = context["quote"]
    market_data = data["market"]
    news_data = data["news"]
    directions = {"up": ("2.0", "상승"), "down": ("-2.0", "하락"), "flat": ("0", "횡보")}
    if market in directions:
        change, label = directions[market]
        result = market_data["result"]
        result["facts"].append(
            {
                **result["facts"][0],
                "name": "change_rate",
                "value": change,
                "unit": "%",
                "sourceRef": "sample-change",
            }
        )
        result.update(interpretation=f"합성 등락률 기준 {label}입니다.", uncertainties=[])
    elif market in {"stale", "unverified"}:
        quote["status"] = market
        quote["asOf"] = "2026-12-09T10:00:00+09:00" if market == "stale" else None
        market_data.pop("result")
        market_data.update(status="INSUFFICIENT_EVIDENCE", message="시세 최신성 확인 불가")
    elif market in {"failed", "insufficient"}:
        context.pop("quote")
        market_data.pop("result")
        if market == "failed":
            market_data.update(
                status="FAILED",
                error={"code": "QUOTE_FAILED", "detail": "모의 시세 조회 실패", "retryable": False},
            )
        else:
            market_data.update(status="INSUFFICIENT_EVIDENCE", message="분석 표본 부족")
    elif market != "normal":
        raise ValueError(f"Unknown market scenario: {market}")

    if news in {"positive", "negative"}:
        claim = news_data["result"]["claims"][0]
        if news == "positive":
            claim["claim"] = "모의 공시에서 신규 계약 체결을 발표했습니다."
        else:
            claim["claim"] = "모의 공시에서 기존 계약 해지를 발표했습니다."
            claim["evidence"][0].update(documentId="doc-2", url="https://example.org/disclosure/2")
    elif news in {"empty", "failed"}:
        news_data.pop("result")
        if news == "empty":
            news_data.update(status="NO_DATA", message="관련 문서 없음")
        else:
            news_data.update(
                status="FAILED",
                error={"code": "SEARCH_FAILED", "detail": "모의 검색 실패", "retryable": False},
            )
    else:
        raise ValueError(f"Unknown news scenario: {news}")
    return DecisionRequest.model_validate(data)


def trading(case: str = "ready") -> TradingRequest:
    data = json.loads((EXAMPLES / "agent-results.json").read_text(encoding="utf-8"))[
        "tradingRequest"
    ]
    data["account"]["heldQuantity"] = 3
    if case != "missing_quantity":
        data["quantity"] = 2
        data["context"]["request"]["query"] = "이 종목 시장가 모의 매수 2주 초안을 만들어 줘."
    if case == "denied":
        data.pop("account")
    elif case == "missing_side":
        data.pop("side")
        data["context"]["request"]["query"] = "이 종목 시장가 2주 초안을 만들어 줘."
    elif case == "missing_type":
        data.pop("orderType")
        data["context"]["request"]["query"] = "이 종목 모의 매수 2주 초안을 만들어 줘."
    elif case in {"limit", "missing_price"}:
        data["orderType"] = "LIMIT"
        data["context"]["request"]["query"] = "이 종목 지정가 모의 매수 2주 초안을 만들어 줘."
        if case == "limit":
            data["limitPrice"] = "35000"
            data["context"]["request"]["query"] = (
                "이 종목 35000원에 모의 매수 2주 초안을 만들어 줘."
            )
    elif case not in {"ready", "missing_quantity"}:
        raise ValueError(f"Unknown trading scenario: {case}")
    return TradingRequest.model_validate(data)
