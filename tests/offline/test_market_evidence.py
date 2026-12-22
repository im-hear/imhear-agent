import pytest

from imhear_agent.schemas.chart import Chart
from imhear_agent.workflows.market.evidence import Horizon, chart_facts, chart_query


@pytest.mark.parametrize(
    ("horizon", "interval", "start", "end"),
    [
        (Horizon.RECENT, "DAY", "2026-11-10", "2026-12-09"),
        (Horizon.QUARTER, "WEEK", "2026-09-07", "2026-12-06"),
        (Horizon.YEAR, "MONTH", "2025-12-01", "2026-11-30"),
    ],
)
def test_completed_windows(agent_context, horizon, interval, start, end):
    query = chart_query(agent_context, horizon)
    assert (query.interval, query.start, query.end) == (interval, start, end)


def test_observed_days_and_extremes():
    common = dict(
        open="100",
        low="90",
        high="120",
        status="provisional",
        partial=False,
        inProgress=False,
        fetchedAt="2026-12-07T01:00:00Z",
    )
    chart = Chart.model_validate(
        dict(
            schemaVersion=1,
            dataset="live-kiwoom-paper",
            symbol="005930",
            interval="WEEK",
            start="2026-11-16",
            end="2026-12-06",
            currency="KRW",
            adjusted=False,
            source="kiwoom-rest-daily",
            coverage="unknown",
            bars=[
                common
                | dict(
                    startDate="2026-11-16",
                    endDate="2026-11-22",
                    close="96",
                    volume=200,
                    observedDays=2,
                ),
                common
                | dict(
                    startDate="2026-11-23",
                    endDate="2026-11-29",
                    close="99",
                    volume=100,
                    observedDays=1,
                    low="80",
                    high="200",
                ),
                common
                | dict(
                    startDate="2026-11-30",
                    endDate="2026-12-06",
                    close="99",
                    volume=300,
                    observedDays=4,
                ),
            ],
        )
    )
    facts = {f.name: f.value for f in chart_facts(chart)}
    assert facts["period_change_rate"] == "3.13"
    assert facts["daily_volume_change_rate"] == "-25.00"
    assert facts["period_high"] == "200" and facts["period_low"] == "80"
