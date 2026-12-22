"""Read-only Spring chart contract. Calendar bounds do not imply full coverage."""

from calendar import monthrange
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from .common import KST, Contract, Day, Symbol, Timestamp

Price = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,11}$")]


class ChartQuery(Contract):
    model_config = ConfigDict(strict=True, str_strip_whitespace=False)
    symbol: Symbol
    interval: Literal["DAY", "WEEK", "MONTH"]
    start: Day
    end: Day

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if not 0 <= (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days < 3660:
            raise ValueError("Expected 1 to 3660 calendar days")
        return self


class ChartBar(Contract):
    model_config = ConfigDict(str_strip_whitespace=False)
    start_date: Day
    end_date: Day
    open: Price
    high: Price
    low: Price
    close: Price
    volume: int = Field(strict=True, ge=0, le=2**63 - 1)
    observed_days: int = Field(strict=True, ge=1)
    partial: bool = Field(strict=True)
    in_progress: bool = Field(strict=True)
    status: Literal["provisional"]
    fetched_at: Timestamp

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        for price in (self.open, self.close):
            if not int(self.low) <= int(price) <= int(self.high):
                raise ValueError("Price outside OHLC range")
        try:
            observed_until = min(
                date.fromisoformat(self.end_date), self.fetched_at.astimezone(KST).date()
            )
        except OverflowError as exc:
            raise ValueError("Invalid collection date") from exc
        if self.observed_days > (observed_until - date.fromisoformat(self.start_date)).days + 1:
            raise ValueError("Impossible observation count")
        return self


class Chart(ChartQuery):
    schema_version: int = Field(ge=1, le=1)
    dataset: Literal["live-kiwoom-paper", "live-kiwoom-real"]
    currency: Literal["KRW"]
    adjusted: bool
    source: Literal["kiwoom-rest-daily"]
    coverage: Literal["unknown"]
    bars: tuple[ChartBar, ...] = Field(strict=False)

    @model_validator(mode="after")
    def validate_buckets(self) -> Self:
        if self.adjusted:
            raise ValueError("Expected unadjusted prices")
        start = date.fromisoformat(self.start).toordinal()
        end = date.fromisoformat(self.end).toordinal()
        previous = start - 1
        for bar in self.bars:
            day = date.fromisoformat(bar.start_date)
            first = last = day.toordinal()
            if self.interval == "WEEK":
                first -= day.weekday()
                last = first + 6
            elif self.interval == "MONTH":
                first -= day.day - 1
                last = first + monthrange(day.year, day.month)[1] - 1
            if (
                day.toordinal() <= previous
                or day.toordinal() != max(first, start)
                or date.fromisoformat(bar.end_date).toordinal() != min(last, end)
                or bar.partial != (first < start or last > end)
            ):
                raise ValueError("Unexpected chart bucket or ordering")
            previous = min(last, end)
        return self
