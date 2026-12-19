"""Explicitly loaded server configuration. Importing this module needs no credentials."""

import os
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator


class LLMSettings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, validate_default=True
    )
    api_key: SecretStr = Field(repr=False)
    base_url: HttpUrl = "https://api.openai.com/v1"
    model: str = Field(default="gpt-4.1-mini", pattern=r"^[A-Za-z0-9._:/-]{1,128}$")
    temperature: float | None = Field(default=0, ge=0, le=2)
    max_output_tokens: int = Field(default=1024, gt=0)
    timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value()
        if not value or not value.isascii() or any(not 33 <= ord(c) <= 126 for c in value):
            raise ValueError("Invalid LLM_API_KEY")
        return key

    @field_validator("base_url")
    @classmethod
    def validate_endpoint(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or any(
            part is not None for part in (url.username, url.password, url.query, url.fragment)
        ):
            raise ValueError("Expected an HTTPS API root without credentials, query or fragment")
        return url

    @classmethod
    def from_env(cls) -> Self:
        values = {
            field: os.environ[key]
            for field in cls.model_fields
            if (key := f"LLM_{field.upper()}") in os.environ
        }
        if values.get("temperature") == "":
            values["temperature"] = None
        return cls.model_validate(values)
