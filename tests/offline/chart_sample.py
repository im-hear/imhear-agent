"""Synthetic Spring v1 chart shared by offline tests."""

QUERY = dict(symbol="005930", interval="DAY", start="2026-12-01", end="2026-12-08")
BAR = dict(
    startDate="2026-12-07",
    endDate="2026-12-07",
    open="69000",
    high="71000",
    low="68000",
    close="70000",
    volume=123,
    observedDays=1,
    partial=False,
    inProgress=False,
    status="provisional",
    fetchedAt="2026-12-07T08:00:00Z",
)
CHART = dict(
    **QUERY,
    schemaVersion=1,
    dataset="live-kiwoom-paper",
    currency="KRW",
    adjusted=False,
    source="kiwoom-rest-daily",
    coverage="unknown",
    bars=[BAR],
)
