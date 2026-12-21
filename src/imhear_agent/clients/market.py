"""Spring's read-only quote API. No broker credentials or model-controlled URLs."""

import asyncio
import logging
import os
from typing import Annotated, Self

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from imhear_agent.schemas import QuoteSnapshot
from imhear_agent.schemas.common import Symbol

_symbol = TypeAdapter(Symbol)


class MarketSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    base_url: HttpUrl
    timeout_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)

    @field_validator("base_url")
    @classmethod
    def validate_root(cls, url: HttpUrl) -> HttpUrl:
        if any(x is not None for x in (url.username, url.password, url.query, url.fragment)):
            raise ValueError("Use a service root without credentials, query or fragment")
        return url

    @classmethod
    def from_env(cls) -> Self:
        return cls.model_validate(
            {
                field: os.environ[key]
                for field in cls.model_fields
                if (key := f"SPRING_MARKET_{field.upper()}") in os.environ
            }
        )


class MarketError(Exception):
    """Spring dependency failure. Never forward upstream messages."""


class InvalidQuote(MarketError):
    """The response is unsafe to use as a quote."""


class InvalidMarketQuery(MarketError):
    """Invalid symbol or request rejected by Spring."""


class _SpringQuote(QuoteSnapshot):
    # Spring owns additional chart and policy fields. Project only the v1 quote contract.
    model_config = ConfigDict(extra="ignore", validate_by_name=False, str_strip_whitespace=False)
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    quote_snapshot_id: str = Field(alias="eventId", pattern=r"^[a-f0-9]{64}$")
    sample: bool = Field(strict=True)

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        if self.sample != (self.status == "sample") or self.sample != self.dataset.startswith(
            "replay-"
        ):
            raise ValueError("Inconsistent replay status")
        if self.dataset != self.dataset.strip() or self.source != self.source.strip():
            raise ValueError("Invalid provenance")
        if self.source.endswith("-rest-price") and self.status != "unverified":
            raise ValueError("REST quotes have no source timestamp")
        return self


class _ErrorBody(BaseModel):
    code: str


def _decode(status: int, raw: bytes, symbol: str) -> QuoteSnapshot | None:
    if status == 400:
        raise InvalidMarketQuery()
    if status == 404:
        if _ErrorBody.model_validate_json(raw).code == "QUOTE_NOT_FOUND":
            return None
        raise MarketError()
    if status != 200:
        raise MarketError()
    data = _SpringQuote.model_validate_json(raw)
    if data.symbol != symbol:
        raise InvalidQuote()
    return QuoteSnapshot.model_validate(
        data.model_dump(by_alias=False, exclude={"sample", "schema_version"})
    )


def _omit_quote_url(record: logging.LogRecord) -> bool:
    # HTTPX includes the entire URL in its INFO request log. Keep other clients' logs.
    return not (record.levelno == logging.INFO and "/api/v1/quotes/" in record.getMessage())


class SpringMarketClient:
    def __init__(
        self, settings: MarketSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ):
        logging.getLogger("httpx").addFilter(_omit_quote_url)
        self.timeout_seconds = settings.timeout_seconds
        self._http = httpx.AsyncClient(
            base_url=str(settings.base_url).rstrip("/") + "/",
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get_quote(self, symbol: str) -> QuoteSnapshot | None:
        try:
            symbol = _symbol.validate_python(symbol, strict=True)
        except ValidationError:
            raise InvalidMarketQuery() from None
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async with self._http.stream("GET", f"api/v1/quotes/{symbol}") as response:
                    if response.status_code in {408, 504}:
                        raise TimeoutError()
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > 64 * 1024:
                            raise InvalidQuote()
                        raw.extend(chunk)
                    return _decode(response.status_code, bytes(raw), symbol)
        except httpx.TimeoutException:
            raise TimeoutError() from None
        except (ValidationError, httpx.DecodingError):
            raise InvalidQuote() from None
        except httpx.TransportError:
            raise MarketError() from None
