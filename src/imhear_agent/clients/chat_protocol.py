"""Translate between the common LLM contract and Chat Completions JSON."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .llm import LLMRequest, LLMResponse, Message, TokenUsage, ToolCall
from .settings import LLMSettings


def _message(message: Message) -> dict:
    data = message.model_dump(by_alias=False, exclude_none=True, exclude={"tool_calls"})
    if message.tool_calls:
        data["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False, allow_nan=False),
                },
            }
            for call in message.tool_calls
        ]
    return data


def _strict_schema(schema: dict) -> dict:
    # Work only on schema nodes, never on field names or enum values.
    result = schema.copy()
    result.pop("default", None)
    if schema.get("type") == "object":
        if schema.get("additionalProperties", False) is not False:
            raise ValueError("Strict outputs require fixed object fields")
        result["additionalProperties"] = False
        result["required"] = list(schema.get("properties", {}))
    for key in ("properties", "$defs"):
        if key in schema:
            result[key] = {k: _strict_schema(v) for k, v in schema[key].items()}
    if "items" in schema:
        result["items"] = _strict_schema(schema["items"])
    if "anyOf" in schema:
        result["anyOf"] = [_strict_schema(item) for item in schema["anyOf"]]
    return result


def completion_body(settings: LLMSettings, request: LLMRequest, schema: dict | None) -> dict:
    body = {
        "model": request.model or settings.model,
        "messages": [_message(m) for m in request.messages],
        "max_completion_tokens": settings.max_output_tokens,
        "store": False,
    }
    if settings.temperature is not None:
        body["temperature"] = settings.temperature
    if schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "result", "strict": True, "schema": _strict_schema(schema)},
        }
    elif request.tools:
        body["tools"] = [{"type": "function", "function": t.model_dump()} for t in request.tools]
    return body


class _WireModel(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class _Function(_WireModel):
    name: str
    arguments: str


class _Call(_WireModel):
    id: str
    type: Literal["function"]
    function: _Function


class _Assistant(_WireModel):
    role: Literal["assistant"]
    content: str | None = None
    tool_calls: list[_Call] | None = None
    refusal: None = None
    function_call: None = None


class _Choice(_WireModel):
    finish_reason: Literal["stop", "tool_calls"]
    message: _Assistant


class _Usage(_WireModel):
    prompt_tokens: int
    completion_tokens: int


class _Completion(_WireModel):
    model: str
    choices: list[_Choice] = Field(min_length=1, max_length=1)
    usage: _Usage | None = None


def _unique_object(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def _invalid_number(value: str):
    raise ValueError("Non-finite JSON number")


def parse_completion(raw: bytes, latency_ms: int) -> LLMResponse:
    data = _Completion.model_validate_json(raw)
    choice = data.choices[0]
    calls = choice.message.tool_calls or []
    if bool(calls) != (choice.finish_reason == "tool_calls"):
        raise ValueError("Inconsistent tool call finish reason")
    usage = data.usage
    return LLMResponse(
        model=data.model,
        latency_ms=latency_ms,
        usage=TokenUsage(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
        if usage
        else None,
        message=Message(
            role="assistant",
            content=choice.message.content,
            tool_calls=tuple(
                ToolCall(
                    id=call.id,
                    name=call.function.name,
                    arguments=json.loads(
                        call.function.arguments,
                        object_pairs_hook=_unique_object,
                        parse_constant=_invalid_number,
                    ),
                )
                for call in calls
            ),
        ),
    )
