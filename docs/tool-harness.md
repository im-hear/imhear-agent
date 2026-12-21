# Tool Harness 사용법

#18은 외부 연결 없이 동작하는 실행 규격을 제공한다. 앱 시작 시 자동 등록되는 Tool은 없다.
서버가 검증한 실행 범위로 실행기를 만들고 한 요청과 한 역할 안에서만 사용한다.

```mermaid
flowchart LR
    R[Registry] -->|역할별 명세| L[LLM]
    L -->|이름과 인자| A[Agent]
    A -->|role과 run_id 확인| E[ScopedToolExecutor]
    R -->|등록 여부와 권한 재검사| E
    E --> I{입력 검증}
    I -->|통과| H[비동기 핸들러 1회]
    H --> O{출력 검증}
    O -->|통과| S[검증된 결과]
    I -->|거절| F[오류 코드]
    H -->|시간 초과 또는 의존성 오류| F
    O -->|거절| F
```

## 초기 허용 목록

| 역할 | 분류 | 등록할 수 있는 이름 |
| --- | --- | --- |
| Market | 금융 | `get_quote` |
| News | 뉴스·공시 | `search_documents` |
| Trading | 모의투자 | `get_order`, `check_order`, `create_draft` |
| Decision | 없음 | 직접 호출 없이 분석 결과를 입력받음 |

새 작업은 `ToolName`과 `group`, Registry의 역할별 허용 목록, 허용 및 차단 테스트를 함께 변경한다.
등록은 서버 코드에서만 한다. 같은 이름을 다시 등록하면 시작 단계에서 실패한다.
등록된 핸들러 구현과 서비스 권한은 별도로 검토한다. 승인·체결·잔고 갱신 경로를 연결하지 않는다.
사용자, 계좌 접근 권한, 자격 증명은 서버에서 검증하고 모델 인자로 받지 않는다.

## 문서 조회 Tool 등록과 실행

저장소 루트에서 가상환경의 Python으로 실행할 수 있는 예제다. 제한 시간 1초는 예제용이다.

```python
import asyncio

from pydantic import Field

from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.contracts import Tool, ToolName, ToolPayload, ToolRequest
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry


class Query(ToolPayload):
    document_id: int = Field(gt=0)


class Document(ToolPayload):
    title: str = Field(min_length=1)


async def lookup(query: Query):
    return {"title": f"모의 공시 {query.document_id}"}


registry = ToolRegistry()
registry.register(
    Tool(
        name=ToolName.SEARCH_DOCUMENTS,
        description="문서 번호로 제목 조회",
        input_type=Query,
        output_type=Document,
        handler=lookup,
        timeout_seconds=1,
    )
)
executor = ScopedToolExecutor(registry, AgentRole.NEWS, run_id="demo-1")
specs = registry.definitions(executor.role)
request = ToolRequest(name=specs[0].name, arguments={"documentId": 1})
outcome = asyncio.run(executor.run(request))
assert outcome.status == "SUCCESS" and outcome.result == {"title": "모의 공시 1"}
```

- 입력은 LLM에 공개한 JSON Schema의 별칭만 사용한다. 실행기는 파싱된 인자를 JSON으로 다시 직렬화해 `model_validate_json`으로 검증한다. Strict 모드에서도 `Decimal`과 `StrEnum`의 유효한 JSON 표현을 허용하며 정수 필드의 숫자 문자열과 추가 필드는 거절한다.
- 원본 정밀도가 필요한 금융 금액은 문자열로 제한하고 계산 단계에서 `Decimal`로 변환한다. JSON 숫자를 이미 부동소수점으로 읽은 경우에는 재직렬화로 정밀도를 복구할 수 없다.
- [LLM Client](llm-client.md)의 `LLMRequest(tools=specs, ...)`에 명세를 넣는다. Agent 내부에서는 `await self.tools.execute(name=call.name, arguments=call.arguments)`로 호출한다.
- `execute`는 성공 시 검증된 매핑을 반환한다. 실패 시 `ToolCallError`를 통해 [Agent](agent-execution.md)가 공통 상태와 오류 코드를 전달한다. 직접 상태를 분기할 때는 `run`의 `ToolResult`를 쓴다.
- `run_id`는 서버가 생성한 비민감 추적 ID다. 로그에는 이 값, 등록된 이름, 소요 시간, 상태와 코드만 남긴다. 미등록 이름은 숨긴다.

## 실패와 복구

| 상황 | 상태 및 오류 코드 |
| --- | --- |
| 역할 또는 실행 ID 불일치 | Agent가 `BLOCKED / TOOL_SCOPE_MISMATCH` 반환 |
| 역할에 없는 등록 Tool | `BLOCKED / TOOL_FORBIDDEN` |
| [현재가 조회](spring-quote.md) 시 시세 미수신 | `NO_DATA` (결과와 오류 없음) |
| 미등록 이름 | `FAILED / TOOL_NOT_FOUND` |
| 요청 또는 응답 위반 | `FAILED / INVALID_TOOL_INPUT` 또는 `INVALID_TOOL_OUTPUT` |
| 조회 타임아웃 또는 어댑터 오류 | `FAILED / TOOL_TIMEOUT` 또는 `TOOL_FAILED` |
| 초안 호출 후 타임아웃, 어댑터 오류, 응답 검증 실패 | `FAILED / DRAFT_OUTCOME_UNKNOWN` |

어댑터는 예상 가능한 의존성 오류를 `raise ToolExecutionError() from exc`로 번역한다.
핸들러는 취소 가능한 비동기 I/O를 사용한다. 시간 제한은 핸들러에 적용되며 동기 블로킹을 강제 종료하지 못한다.
취소는 STOPPED로 기록 후 전파한다. 예상하지 못한 결함도 상위 경계로 전파한다.

자동 재시도는 없다. 응답 유실이나 취소가 외부 작업의 취소를 보장하지 않는다.
Spring 연동 전에 영속 작업 ID, 멱등 키, 같은 작업의 결과 확인과 서버 인가를 구현해야 한다.
현재 실행기는 별도 호출이나 재개에 걸친 중복 방지를 보장하지 않는다.

## 로컬 측정

Darwin arm64, Python 3.13.18, Pydantic 2.14.4에서 실행했다. 각 조건은 10배치 워밍업 후 1,000건씩 3회 측정했다.
표는 각 회차의 p50과 p95 범위이며 단위는 µs다.

```sh
.venv/bin/python benchmarks/tool_execution.py
.venv/bin/python benchmarks/agent_execution.py
```

신규 Tool 경로는 모의 제목 10건을 반환한다. 모든 요청에서 호출 1회, 동일 실행 ID, 정확한 결과를 확인했다.
외부 I/O, 모델, 로그 저장 비용은 제외했다. 합의된 지연 예산이 없어 첫 기준값으로 기록한다.

| 동시 요청 | Tool p50 | Tool p95 |
| --- | --- | --- |
| 1 | 20.1–20.2 | 21.9–26.7 |
| 10 | 54.7–55.0 | 62.1–62.6 |

Agent 실행 범위 검사 전후에는 기존 병렬 분석과 결과 병합 전체를 비교했다. Tool 호출은 없다.
첫 측정에서 p95 변동이 커 같은 조건으로 다시 측정했다.

| 근거 수 / 동시 요청 | 전 47ddc28 p50 / p95 | 후 3c5a30d p50 / p95 | 후 재측정 p50 / p95 |
| --- | --- | --- | --- |
| 1 / 1 | 83.7–84.0 / 95.7–130.2 | 85.2–85.3 / 127.0–152.6 | 84.2–85.4 / 90.8–94.9 |
| 1 / 10 | 314.5–321.8 / 374.2–376.0 | 325.2–335.6 / 398.0–515.0 | 324.9–334.2 / 376.9–395.2 |
| 10 / 1 | 116.0–118.7 / 130.0–188.6 | 119.7–120.1 / 157.1–214.5 | 119.3–120.3 / 125.5–148.0 |
| 10 / 10 | 602.7–606.3 / 780.2–879.7 | 599.8–613.6 / 840.2–892.8 | 600.4–602.1 / 719.0–724.4 |

근거 1건, 동시 요청 10개 조건에서는 p50이 약 10µs 늘었다. 나머지 조건에서 p95 증가는 일관되지 않았다.
실제 Spring·RAG 지연 및 모델 비용은 연동 후 별도 측정한다.
