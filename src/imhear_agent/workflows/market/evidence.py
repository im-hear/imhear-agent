"""Compute reproducible facts from a pinned quote and completed Spring buckets."""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import StrEnum

from imhear_agent.schemas import AgentContext, QuoteSnapshot
from imhear_agent.schemas.analysis import MarketFact
from imhear_agent.schemas.chart import Chart, ChartQuery
from imhear_agent.schemas.common import KST


class Horizon(StrEnum):
    RECENT = "recent"
    QUARTER = "quarter"
    YEAR = "year"


def chart_query(context: AgentContext, horizon: Horizon) -> ChartQuery:
    today = context.cutoff_at.astimezone(KST).date()
    # End before the current calendar bucket, even when markets are closed.
    if horizon == Horizon.YEAR:
        stop = today.replace(day=1)
        start = stop.replace(year=stop.year - 1)
        interval = "MONTH"
    elif horizon == Horizon.QUARTER:
        stop = today - timedelta(days=today.weekday())
        start = stop - timedelta(weeks=13)
        interval = "WEEK"
    else:
        stop = today
        start = stop - timedelta(days=30)
        interval = "DAY"
    return ChartQuery.model_validate(
        dict(
            symbol=context.symbol,
            interval=interval,
            start=start.isoformat(),
            end=(stop - timedelta(days=1)).isoformat(),
        )
    )


def quote_facts(quote: QuoteSnapshot | None) -> list[MarketFact]:
    if not quote or quote.status != "fresh":
        return []
    values = [("price", quote.price, quote.currency)]
    if quote.previous_close_status == "AVAILABLE":
        values.extend(
            [
                ("previous_close", quote.previous_close, "KRW"),
                ("change_amount", quote.change_amount, "KRW"),
                ("change_rate", quote.change_rate, "%"),
            ]
        )
    return [
        MarketFact(
            name=name,
            value=value,
            unit=unit,
            source=quote.source,
            source_ref=quote.quote_snapshot_id,
            as_of=quote.as_of,
        )
        for name, value, unit in values
    ]


def _percent(first: int, last: int) -> str:
    with localcontext() as ctx:
        ctx.prec = 50
        rate = (Decimal(last - first) * 100 / first).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    return str(rate if rate else abs(rate))


def chart_facts(chart: Chart) -> list[MarketFact]:
    bars = [bar for bar in chart.bars if not bar.partial and not bar.in_progress]
    if len(bars) < 2:
        return []
    first, last = bars[0], bars[-1]
    as_of = max(bar.fetched_at for bar in bars)
    ref = f"{chart.dataset}:{chart.symbol}:{chart.interval}:{first.start_date}:{last.end_date}"
    values = [
        ("first_close", first.close, "KRW"),
        ("last_close", last.close, "KRW"),
        ("period_change_rate", _percent(int(first.close), int(last.close)), "%"),
        ("period_high", str(max(int(bar.high) for bar in bars)), "KRW"),
        ("period_low", str(min(int(bar.low) for bar in bars)), "KRW"),
        ("first_volume", str(first.volume), "주"),
        ("last_volume", str(last.volume), "주"),
        ("first_observed_days", str(first.observed_days), "일"),
        ("last_observed_days", str(last.observed_days), "일"),
    ]
    # Compare volume per observed day without rounding intermediate averages.
    if first.volume:
        values.append(
            (
                "daily_volume_change_rate",
                _percent(first.volume * last.observed_days, last.volume * first.observed_days),
                "%",
            )
        )
    return [
        MarketFact(
            name=name, value=value, unit=unit, source=chart.source, source_ref=ref, as_of=as_of
        )
        for name, value, unit in values
    ]
