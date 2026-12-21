"""Single-attempt asynchronous Chat Completions adapter."""

import asyncio
from time import perf_counter
from typing import Self

import httpx

from .chat_protocol import completion_body, parse_completion
from .llm import LLMClient, LLMError, LLMErrorCode, LLMRequest, LLMResponse
from .settings import LLMSettings

_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class ChatCompletionsClient(LLMClient):
    def __init__(
        self, settings: LLMSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._http = httpx.AsyncClient(
            base_url=str(settings.base_url).rstrip("/") + "/",
            headers={"Authorization": f"Bearer {settings.api_key.get_secret_value()}"},
            timeout=settings.timeout_seconds,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, body: dict) -> bytes:
        async with self._http.stream("POST", "chat/completions", json=body) as response:
            if response.status_code in {408, 504}:
                raise LLMError(LLMErrorCode.TIMEOUT)
            if response.status_code in {429, 500, 502, 503}:
                raise LLMError(LLMErrorCode.UNAVAILABLE)
            if not response.is_success:
                raise LLMError(LLMErrorCode.FAILED)
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > _MAX_RESPONSE_BYTES:
                    raise LLMError(LLMErrorCode.INVALID_RESPONSE)
                raw.extend(chunk)
            return bytes(raw)

    async def _generate(self, request: LLMRequest, *, output_schema: dict | None) -> LLMResponse:
        try:
            body = completion_body(self._settings, request, output_schema)
        except ValueError:
            raise LLMError(LLMErrorCode.FAILED) from None
        start = perf_counter()
        try:
            async with asyncio.timeout(self._settings.timeout_seconds):
                raw = await self._post(body)
        except (TimeoutError, httpx.TimeoutException):
            raise LLMError(LLMErrorCode.TIMEOUT) from None
        except httpx.DecodingError:
            raise LLMError(LLMErrorCode.INVALID_RESPONSE) from None
        except httpx.TransportError:
            raise LLMError(LLMErrorCode.UNAVAILABLE) from None
        try:
            return parse_completion(raw, round((perf_counter() - start) * 1000))
        except (ValueError, RecursionError):
            raise LLMError(LLMErrorCode.INVALID_RESPONSE) from None
