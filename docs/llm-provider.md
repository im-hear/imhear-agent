# Chat Completions Provider 사용법

#26은 [공통 LLMClient](llm-client.md)에 주입하는 HTTPX 기반 비동기 구현체다.
기본 설정은 [GPT-4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini)의
[Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) 규격을 따른다.
해당 모델의 Function calling과 Structured outputs 지원을 기준으로 선택했다.
GMS 등 다른 게이트웨이는 모델 제공 여부, 경로, Bearer 인증과 요청 필드 호환성을 확인한 뒤 사용한다.

## 설정

운영에서는 서버 환경변수로 주입한다. 로컬에서는 추적되지 않는 `.env`에 [.env.example](../.env.example)의 필요한 항목을 복사한다.
`from_env()`는 프로세스 환경을 읽는다. 파일을 자동으로 검색하지 않는다.

| 변수 | 기본값 및 조건 |
| --- | --- |
| LLM_API_KEY | 실제 클라이언트 생성 시 필수. 공백 없는 ASCII 키 |
| LLM_BASE_URL | https://api.openai.com/v1 · 서버에서 신뢰하는 HTTPS API 루트만 지정. 그 뒤에 chat/completions를 붙인다. |
| LLM_MODEL | gpt-4.1-mini · 서버가 지정한 LLMRequest.model이 있으면 요청 설정 우선 |
| LLM_TEMPERATURE | 0 · 0~2, 빈 문자열이면 요청에서 제외 |
| LLM_MAX_OUTPUT_TOKENS | 1024 · 양의 정수, max_completion_tokens로 전달 |
| LLM_TIMEOUT_SECONDS | 30 · 연결과 응답 수신 전체에 적용하는 양의 초 단위 제한 |

키는 반드시 해당 서버용으로만 발급한다. 게이트웨이 키를 사용할 때는 키와 대상 URL을 함께 설정한다.
URL과 모델을 사용자 입력으로 받지 않는다. 요청은 store=false로 보내며 사용자 대화와 계좌 원문은 호출자가 미리 제외한다.
로그에는 원문과 인증 헤더를 기록하지 않는다. 설정 오류를 노출할 때 Pydantic의 원본 입력도 제외한다.

## 호출과 종료

```python
from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings


async def example():
    request = LLMRequest(messages=(Message(role="user", content="OK만 출력하세요."),))
    async with ChatCompletionsClient(LLMSettings.from_env()) as client:
        reply = await client.generate(request)
        return reply.message.content, reply.model, reply.usage, reply.latency_ms
```

서비스에서는 lifespan에서 클라이언트를 생성해 연결 풀을 공유하고 종료할 때 `aclose()`를 호출한다.
각 Agent에는 `llm=client`로 주입한다. 테스트에서는 같은 자리에 `MockLLMClient`를 전달한다.
[동일한 NewsAgent로 두 구현을 검증한 예제](../tests/offline/test_provider_handoff.py)를 참고한다.

- 일반 호출은 텍스트와 복수 함수 호출을 함께 받을 수 있다. 함수 인자는 JSON 객체로 파싱한다. 등록 여부, 권한과 구체적인 인자 검증 및 실행은 [Tool Harness](tool-harness.md)가 맡는다.
- 후속 호출에는 assistant 메시지와 각 ID에 대응하는 tool 결과를 모두 넣는다. 모델 재호출과 단계 제한은 워크플로우에서 관리한다.
- `generate_structured(request, schema=...)`는 도구를 노출하지 않는다. [Strict JSON Schema](https://developers.openai.com/api/docs/guides/structured-outputs)에 맞춰 고정 필드 객체를 사용하고 모든 키를 필수로 지정한다. 선택값은 null을 허용하도록 선언한다. 임의 키 딕셔너리와 제공자가 지원하지 않는 스키마는 피한다.
- 응답의 실제 모델명, 제공된 토큰 수, HTTP 왕복 시간(ms)은 공통 응답으로 전달한다. 사용량이 누락되면 None이다. INFO 로그는 최종 검증 결과, 클라이언트 종류, 전체 소요 시간과 사용량만 기록한다.

## 오류 및 호출 제한

| 조건 | 공통 오류 |
| --- | --- |
| 408, 504, 타임아웃 | LLM_TIMEOUT |
| 전송 장애, 429, 500, 502, 503 | LLM_UNAVAILABLE |
| 인증·권한 오류, 리다이렉트, 기타 HTTP 실패 | LLM_FAILED |
| 거절, 잘린 응답, 형식 위반, 허용되지 않은 함수, 2 MiB 초과 | INVALID_LLM_RESPONSE |

자동 재시도와 리다이렉트는 없다. TIMEOUT 및 UNAVAILABLE은 상위 계층의 재시도 검토 대상이다.
요청 예산과 외부 효과를 먼저 확인한다. 취소는 호출자에게 전파한다.

## 검증

```sh
# 오프라인 기본 테스트
uv run --frozen pytest -q

# 실제 모델 3회 호출. 과금 가능. 저장소 루트의 로컬 .env 사용
uv run --frozen --env-file .env pytest -q -s tests/live_provider.py
```

실모델 테스트는 기본 pytest 수집에서 제외한다. 고정된 합성 입력에 대한 OK 응답, 정형 제목, 함수 이름과 인자를 확인한다.
실제 도구는 실행하지 않는다. SSAFY GMS의 [GPT-4.1 mini](https://gms.ssafy.io/web/guide/gpt-4.1-mini)를
사용할 때는 LLM_BASE_URL을 `https://gms.ssafy.io/gmsapi/api.openai.com/v1`로 지정한다.

### GMS 연동 확인

첫 일반 응답이 요청한 문자열 대신 확인 문구를 반환해 테스트가 중단됐다. 복사할 문자열을 따옴표로 구분하고
동일한 기대값으로 다시 실행했다. 아래는 성공한 실행 1회의 결과이며 최초 호출은 합계에서 제외했다.
응답 모델은 `gpt-4.1-mini-2025-04-14`였다.

| 검증 항목 | 입력 / 출력 토큰 | HTTP 왕복 시간 |
| --- | --- | --- |
| 일반 텍스트 OK | 30 / 1 | 1,224 ms |
| 구조화된 제목 | 55 / 8 | 1,348 ms |
| search_documents 함수명과 인자 | 58 / 17 | 1,208 ms |

세 경로의 응답 계약을 확인했다. 실제 차감 크레딧, 금융 답변 품질 및 반복 부하 성능은 측정하지 않았다.

### 로컬 성능 측정

Darwin arm64, Python 3.13.18, Pydantic 2.14.4, HTTPX 0.29.0에서 동시성 1로 각 모드 100회 워밍업 후 1,000회씩 3회 측정했다.
각 칸은 p50 / p95의 회차별 범위(µs)다. INFO 로그 저장 및 실제 네트워크·추론은 제외했다.

| 명령 및 기준 | 일반 텍스트 | 구조화 출력 |
| --- | --- | --- |
| python benchmarks/llm_client.py · a3399b0 Mock | 14.9–15.0 / 18.2–18.3 | 106.5–107.7 / 197.3–256.2 |
| python benchmarks/llm_client.py · 956c165 Mock | 13.2–13.3 / 13.7–15.2 | 94.5–95.2 / 142.0–230.4 |
| python benchmarks/provider.py · 61cb2da HTTPX MockTransport | 128.7–132.5 / 144.1–158.2 | 275.0–279.5 / 472.8–509.9 |

기존 Mock 경로에서 일관된 지연 증가는 관찰되지 않았다. 신규 HTTP 경로는 응답과 토큰 수 일치, 요청당 전송 1회를 확인했다.
지연 예산은 미정이며 두 벤치마크는 서로 다른 경로를 측정한다.
