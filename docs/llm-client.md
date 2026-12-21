# LLM Client와 Mock 사용법

[#17](https://github.com/im-hear/imhear-agent/issues/17)에서 [공통 클라이언트](../src/imhear_agent/clients/llm.py)와 [테스트용 Mock](../src/imhear_agent/clients/mock.py)을 정의했다. #16의 내부 호출 `generate(prompt=...)`를 `generate(LLMRequest(...))`로 교체했다. 기존 Agent의 생성자와 `run` 사용법은 동일하다. 실제 호출 환경과 모델 설정은 [Provider 사용법](llm-provider.md)을 참고한다.

## 실행 예제

저장소 루트에서 `uv sync --frozen` 후 다음 예제를 `uv run python`으로 실행한다. API 키가 필요 없다.

```python
import asyncio

from imhear_agent.clients.llm import LLMRequest, Message, ToolDefinition
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas.common import Contract


class Summary(Contract):
    title: str


async def example():
    client = MockLLMClient(
        {
            "model": "fixture",
            "message": {
                "role": "assistant",
                "content": "문서를 확인할게요.",
                "toolCalls": [{"id": "c1", "name": "lookup", "arguments": {"id": "doc-1"}}],
            },
        },
        {
            "model": "fixture",
            "message": {
                "role": "assistant",
                "content": '{"title":"예시 공시"}',
            },
            "usage": {"inputTokens": 20, "outputTokens": 5},
            "latencyMs": 2,
        },
    )
    messages = (
        Message(role="system", content="제공된 자료만 사용하세요."),
        Message(role="user", content="예시 공시 제목을 알려줘."),
    )
    tool = ToolDefinition(
        name="lookup",
        description="문서 조회",
        parameters={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    )
    first = await client.generate(LLMRequest(messages=messages, tools=(tool,)))
    call = first.message.tool_calls[0]
    # 이 예제에서는 실제 도구를 실행하지 않고 합성 결과를 넣는다.
    result = Message(role="tool", tool_call_id=call.id, content='{"title":"예시 공시"}')
    followup = LLMRequest(messages=(*messages, first.message, result))
    final = await client.generate_structured(followup, schema=Summary)
    assert final.result.title == "예시 공시"
    assert client.calls[1].output_schema == Summary.model_json_schema()
    print(final.result.title, final.usage.output_tokens)


asyncio.run(example())
```

## 호출 규칙

- `LLMRequest`는 비어 있지 않은 messages와 선택적인 model, tools를 받는다. system은 맨 앞에 한 번만 허용한다. 사용자 입력이나 문서 내용을 system 지침으로 승격하지 않는다.
- `generate`의 응답은 먼저 `response.message.tool_calls`를 확인한다. 호출이 있으면 함께 온 `content`는 중간 안내로 취급하고 원래 assistant 메시지 전체를 후속 요청에 포함한다. 이때 텍스트는 생략하거나 null 또는 빈 문자열로 보낼 수 있다. 호출이 없으면 공백 이외의 텍스트가 필요하다.
- 요청에 명시한 도구 이름만 응답으로 허용한다. 호출 ID는 이력 안에서 유일해야 하며 각 호출에 대해 toolCallId가 일치하는 결과를 한 번씩 전달한 뒤 다음 메시지를 보낸다. 실제 인자 스키마 검증, 권한과 실행은 #18에서 처리한다. 호출 요청 자체는 실행 허가가 아니다.
- `generate_structured`는 Pydantic 모델의 JSON Schema를 어댑터에 전달한다. 최종 JSON 본문을 strict 모드로 파싱하고 `result`에 담는다. 도구 호출은 이 모드에서 거부한다. 미정의 필드 처리 정책은 출력 모델을 따르므로 공통 Contract를 권장한다.
- 응답 model은 필수다. usage와 latencyMs는 미제공이면 null이다. 토큰 수와 지연 시간은 0 이상의 정수다. 예제의 수치는 합성값이다.
- 어댑터는 `LLMClient._generate`를 구현한다. 반환값은 LLMResponse, 동일한 구조의 dict 또는 전체 응답을 직렬화한 JSON 문자열이다. 모델이 만든 JSON 본문은 message.content 안에 넣는다. 실행 식별자, 권한, 계좌 원문을 모델에 맡기지 않는다.

## 오류 처리와 테스트

잘못된 요청은 호출 전에 ValidationError로 거부한다. 아래 오류는 LLMError로 전달한다. 실제 타임아웃 설정은 어댑터가 맡고 이 계층에서는 TimeoutError를 변환한다.

| 코드 | 조건 | 단일 모델 호출 재시도 후보 |
| --- | --- | --- |
| LLM_TIMEOUT | 응답 시간 초과 | 예 |
| LLM_UNAVAILABLE | 어댑터가 분류한 일시적 장애 | 예 |
| LLM_FAILED | 그 외 예상된 모델 호출 실패 | 아니요 |
| INVALID_LLM_RESPONSE | 응답·JSON·도구 호출 검증 실패 | 아니요 |

자동 재시도는 수행하지 않는다. Agent는 오류 코드를 유지한 채 FAILED를 반환하며 전체 작업의 retryable은 false다. 이전 단계의 외부 작업을 중복 수행하지 않기 위해서다. 취소와 예기치 않은 구현 오류는 호출자에게 전파한다.

Mock은 생성자에 넘긴 응답을 순서대로 하나씩 소비한다. 예를 들어 `MockLLMClient(TimeoutError(), reply)`는 첫 호출에서 시간 초과를 재현하고 다음 명시적 호출에 reply를 반환한다. 추가 호출은 AssertionError로 드러낸다. `calls`에는 요청 사본과 출력 스키마가 남으므로 합성 입력만 사용하고 테스트마다 별도 인스턴스를 생성한다. [테스트 사례](../tests/test_llm.py)를 참고한다.

## 로컬 측정

`uv run --frozen python benchmarks/llm_client.py`로 [고정 응답 벤치마크](../benchmarks/llm_client.py)를 실행한다. 2026-12-15, macOS arm64, Python 3.13.18, Pydantic 2.14.4. 요청당 사용자 메시지 1개, 단일 동시 요청, 회차마다 100건 예열 후 1,000건씩 3회 측정했다.

| 응답 | 회차별 p50 범위 | 회차별 p95 범위 |
| --- | ---: | ---: |
| 텍스트 | 9.5~10.0μs | 10.5~11.5μs |
| 문자열 필드 1개인 구조화 출력 | 71.5~77.4μs | 131.9~225.3μs |

요청 재검증, 호출 기록, 응답 검증을 포함한다. 구조화 출력에는 매 호출의 JSON Schema 생성과 본문 파싱이 포함된다. 모델·네트워크·도구 실행은 제외했다. 새 호출 규격의 로컬 기준값이며 운영 목표는 미정이다.
