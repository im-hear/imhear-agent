"""Public evidence summary of a verified MarketResponse, without the original prompt."""

from decimal import Decimal
from typing import Literal

from imhear_agent.schemas import AgentContext, MarketResponse
from imhear_agent.schemas.common import Contract, Symbol, Text, Timestamp

from .evidence import Horizon


class MarketReply(Contract):
    symbol: Symbol
    status: Literal["SUCCESS", "PARTIAL", "INSUFFICIENT_EVIDENCE", "CLARIFY"]
    answer: Text
    horizon: Horizon | None = None
    source_ref: Text | None = None
    as_of: Timestamp | None = None


def summarize(context: AgentContext, result: MarketResponse, horizon: Horizon) -> MarketReply:
    context.check_scope(result)
    data = result.result
    if data:
        data.check_context(context)
    facts = {f.name: f for f in data.facts} if data else {}
    label = {
        Horizon.RECENT: "최근 30일",
        Horizon.QUARTER: "직전 13주",
        Horizon.YEAR: "직전 12개월",
    }[horizon]
    period = facts.get("period_change_rate")
    if not data or not period:
        return MarketReply(
            symbol=context.symbol,
            status="INSUFFICIENT_EVIDENCE",
            horizon=horizon,
            answer=f"{label} 흐름을 비교할 완료된 차트 데이터가 부족해요.",
        )
    start, end = period.source_ref.split(":")[-2:]
    rate = Decimal(period.value)
    change = f"{abs(rate)}% {'상승' if rate > 0 else '하락'}" if rate else "보합"
    lines = [f"{label} 중 관측한 {start}부터 {end}까지 종가 기준 {change}입니다."]
    volume = facts.get("daily_volume_change_rate")
    if volume:
        lines.append(f"첫 봉 대비 마지막 봉의 일평균 거래량 변화율은 {volume.value}%입니다.")
    if "고점" in context.request.query or "고가" in context.request.query:
        high = int(facts["period_high"].value)
        lines.append(f"관측 기간 최고가는 {high:,}원입니다.")
        if "price" in facts and high:
            gap = (Decimal(facts["price"].value) - high) * 100 / high
            lines.append(f"최고가 대비 현재가 차이는 {gap:.2f}%입니다.")
        else:
            lines.append("최신 현재가를 확인할 수 없어 고점과 비교할 수 없어요.")
    lines.extend([data.interpretation, *data.uncertainties, *data.risks])
    return MarketReply(
        symbol=context.symbol,
        status=result.status,
        horizon=horizon,
        answer=" ".join(lines),
        source_ref=period.source_ref,
        as_of=period.as_of,
    )
