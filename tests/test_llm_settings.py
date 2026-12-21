import pytest
from pydantic import ValidationError

from imhear_agent.clients.settings import LLMSettings


def test_load_only_when_requested(monkeypatch):
    for field in LLMSettings.model_fields:
        monkeypatch.delenv(f"LLM_{field.upper()}", raising=False)
    with pytest.raises(ValidationError):
        LLMSettings.from_env()
    monkeypatch.setenv("LLM_API_KEY", "fixture-secret")
    monkeypatch.setenv("LLM_TEMPERATURE", "")
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "256")
    settings = LLMSettings.from_env()
    assert settings.temperature is None and settings.max_output_tokens == 256
    assert "fixture-secret" not in repr(settings) + settings.model_dump_json()


@pytest.mark.parametrize(
    "bad",
    [
        {"api_key": ""},
        {"api_key": "bad\nkey"},
        {"temperature": 3},
        {"model": " "},
        {"max_output_tokens": 0},
        {"timeout_seconds": "inf"},
        {"base_url": "http://example.org"},
        {"base_url": "https://user:pass@example.org"},
        {"base_url": "https://example.org?token=bad"},
    ],
)
def test_bad_configuration(bad):
    with pytest.raises(ValidationError) as exc:
        LLMSettings.model_validate({"api_key": "fixture-secret", **bad})
    assert "fixture-secret" not in str(exc.value)
