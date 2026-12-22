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
| Market | 금융 | `get_quote`, `get_chart` |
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
| [시세 조회](spring-quote.md) 시 현재가 미수신 또는 빈 차트 | `NO_DATA` (결과와 오류 없음) |
| 미등록 이름 | `FAILED / TOOL_NOT_FOUND` |
| 요청 또는 응답 위반 | `FAILED / INVALID_TOOL_INPUT` 또는 `INVALID_TOOL_OUTPUT` |
| 조회 타임아웃 또는 어댑터 오류 | `FAILED / TOOL_TIMEOUT` 또는 `TOOL_FAILED` |
| 초안 호출 후 타임아웃, 어댑터 오류, 응답 검증 실패 | `FAILED / DRAFT_OUTCOME_UNKNOWN` |

어댑터는 예상 가능한 의존성 오류를 `raise ToolExecutionError() from exc`로 번역한다.
핸들러는 취소 가능한 비동기 I/O를 사용한다. 시간 제한은 핸들러에 적용되며 동기 블로킹을 강제 종료하지 못한다.
취소는 STOPPED로 기록 후 전파한다. 예상하지 못한 결함도 상위 경계로 전파한다.

자동 재시도는 없다. 응답 유실이나 취소가 외부 작업의 취소를 보장하지 않는다.
Spring 연동 전에 영속 작업 ID, 멱등 키, 같은 작업의 결과 확인과 서버 인가를 구현해야 한다.
일반 실행기는 호출 간 중복을 막지 않는다. 모의투자 전용 실행기의 보장 범위는 아래와 같다.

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

## 모의투자 Tool 연결 (#37)

[trading.py](../src/imhear_agent/tools/trading.py)의 `TradingPort`는 Spring 어댑터가 구현할 인터페이스다.
인증·계좌 선택·HTTP 전송은 포함하지 않는다. [#36 주문 조건](agent-schemas.md)을 그대로 사용한다.

### 서버에서 준비할 값

1. Spring에서 인증한 회원, 소유권을 확인한 계좌, 해당 계좌의 스냅샷 ID로 `AccountBinding`을 만든다. 브라우저나 모델이 전달한 ID만으로 생성하지 않는다. 토큰과 쿠키는 사용자별 어댑터 내부에서만 관리한다.
2. 서버가 검증한 TradingRequest와 binding으로 요청마다 `TradingScope`를 만든다. 계좌 스냅샷이 없거나 ID가 다르면 생성할 수 없다. 요청과 어댑터를 다른 사용자와 공유하지 않는다. HTTP 요청마다 Spring이 다시 인가한다.
3. `trading_executor(scope, port)`를 TradingAgent의 tools에 주입한다. 다른 실행 ID에 같은 레지스트리를 사용할 수 없다. Agent.run은 종목·버전·스냅샷·주문 조건을 포함해 바인딩한 요청 전체를 비교한다. 호출 직전에도 port.binding의 회원·계좌·스냅샷을 대조한다.
4. LLM에는 허용된 Tool 정의만 전달한다. 전체 요청, 어댑터, scope, 계좌 정보 및 민감한 조회 결과를 직렬화하거나 로그·프롬프트에 복사하지 않는다. Tool 결과는 서버 내부에서 검증한 뒤 목적에 필요한 값만 사용한다.

### 종혁 담당 어댑터 계약

세 Tool은 TRADING 전용이며 입력은 모두 `{}`다. 추가 인자는 거절한다. 아래 조건이 충족된 Tool만 등록한다.

| Tool | 등록 조건 / 어댑터 호출 | Spring 응답 및 내부 결과 |
| --- | --- | --- |
| get_order | 서버가 조회 대상 order_number를 지정. get_order(number) | 당일 주문 내역에서 해당 행을 선택하고 상위 accountId를 붙인다. 계좌·종목·주문번호 확인 후 방향, 수량, 체결·잔여 수량, 상태만 반환한다. |
| check_order | 주문 조건 완성. check_order(terms) | order-capacity에 symbol, side, orderType, 지정가일 때만 limitPrice를 전달한다. 일치 여부 확인 후 availableAmount, availableQuantity, referencePrice, fetchedAt만 반환한다. |
| create_draft | 직접 초안 또는 [분석 기반 인계](agent-execution.md#인계-계약-38) 검증 통과, 완전한 조건, 서버의 명시적 draft_key. create_draft(body, key=...) | order-drafts 본문과 Idempotency-Key를 전달한다. 계좌와 v1 DRAFT 응답을 확인하고 #36 Draft만 반환한다. 승인·전송 Tool은 제공하지 않는다. |

권한이 없는 조회는 `ToolAccessDenied`로 전달한다. 정상 조회 결과가 없으면 None을 반환한다. 수량 0은 유효한 조회 결과다.
확실한 거부는 BLOCKED / TOOL_FORBIDDEN, 빈 조회는 NO_DATA, 응답 불일치는 INVALID_TOOL_OUTPUT으로 처리한다.
외부 오류는 원문을 노출하지 않고 ToolExecutionError로 변환한다. 쓰기 결과가 불명확하면 ToolAccessDenied로 변환하지 않는다.

### 중복과 복구

- 서버가 사용자별로 확정한 초안 의도 한 건에 UUID를 한 번 발급하고 회원·계좌·조건에 연결해 보관한다. 조회 전용이면 키를 생략한다. 모델은 키를 발급하거나 교체할 수 없다. 조건 변경 시에는 사용자 의도를 다시 확인한다.
- 같은 scope를 공유하는 실행기는 전송 직전 한 번만 키를 사용할 수 있다. 이후 동시·반복 호출은 BLOCKED다. 초안 호출 중 타임아웃, 응답 오류는 FAILED / DRAFT_OUTCOME_UNKNOWN으로 반환하며 재시도하지 않는다. 취소는 전파하고 키를 다시 열지 않는다.
- 새 scope, 다른 프로세스, 서버 재시작에는 메모리의 차단 상태가 전달되지 않는다. 재개 시 새 키를 발급하거나 자동으로 전송하지 않는다. 서버가 기존 요청의 처리 결과를 대조하고, 영속 상태 관리와 Spring 멱등성은 실제 연동에서 검증한다.

### 등록 및 호출 예제

저장소 루트에서 합성 데이터로 실행한다. 실제 사용자나 외부 API는 사용하지 않는다.

```python
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from imhear_agent.schemas import TradingRequest
from imhear_agent.tools.trading import AccountBinding, TradingPort, TradingScope, trading_executor

raw = json.loads(Path("docs/examples/agent-results.json").read_text())["tradingRequest"]
request = TradingRequest.model_validate({**raw, "quantity": 2})
binding = AccountBinding("mock-member", "mock-account", request.account.account_snapshot_id)
port = AsyncMock(spec=TradingPort)
port.binding = binding
port.create_draft.return_value = {
    "version": 1,
    "status": "DRAFT",
    "draftId": "mock-draft",
    "accountId": "mock-account",
    "symbol": "005930",
    "side": "BUY",
    "quantity": "2",
    "orderType": "MARKET",
}
scope = TradingScope(binding, request, draft_key=uuid4())
tools = trading_executor(scope, port)
call = {"name": "create_draft", "arguments": {}}
assert asyncio.run(tools.run(call)).status == "SUCCESS"
assert asyncio.run(tools.run(call)).status == "BLOCKED"
port.create_draft.assert_awaited_once()
```

[오프라인 테스트](../tests/offline/test_trading_scope.py)에서 나머지 조회 응답과 실패 예제를 확인할 수 있다.
