# Agent 하나를 독립적으로 실행하기

[공통 스키마](agent-schemas.md)를 사용한다. [실행 인터페이스](../src/imhear_agent/workflows/agent.py)에서 역할을 선택하고 해당 클래스의 `_run`만 구현한다. 호출자는 공통 검증을 거치는 `await agent.run(request)`를 사용한다.

| 역할 식별자 | 상속할 클래스 | 입력 | 반환 |
| --- | --- | --- | --- |
| market | MarketAgent | AgentContext | MarketResponse |
| news | NewsAgent | AgentContext | NewsResponse |
| decision | DecisionAgent | DecisionRequest | DecisionResponse |
| trading | TradingAgent | TradingRequest | TradingResponse |

`role`은 작업 종류를 식별한다. 개별 실행은 `run_id`로 구분한다. Decision과 Trading은 `request.context`로 동일한 분석 기준을 읽는다. 계좌 정보는 두 역할의 요청에서만 선택적으로 받는다.

## 실행 예제

저장소 루트에서 `uv sync --frozen` 후 다음 코드를 `uv run python`으로 실행한다. 수량이 없는 예시 입력을 사용하므로 모델이나 외부 서비스 없이 추가 질문을 확인할 수 있다.

```python
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

from imhear_agent.schemas import TradingRequest, TradingResponse
from imhear_agent.workflows.agent import TradingAgent


class ExampleTrading(TradingAgent):
    async def _run(self, request: TradingRequest) -> TradingResponse:
        ctx = request.context
        if request.quantity is not None:
            raise NotImplementedError("수량 누락 예시만 지원합니다.")
        return TradingResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="NEEDS_INPUT",
            message="몇 주를 원하시나요?",
        )


data = json.loads(Path("docs/examples/agent-results.json").read_text(encoding="utf-8"))
request = TradingRequest.model_validate(data["tradingRequest"])
tools = AsyncMock(role=ExampleTrading.role, run_id=request.context.run_id)
agent = ExampleTrading(llm=AsyncMock(), tools=tools)
response = asyncio.run(agent.run(request))
assert response == TradingResponse.model_validate(data["tradingResponse"])
print(response.status, response.message)
```

### 의존성 주입

- 생성자에 `llm`과 `tools`를 키워드로 전달한다. 실제 클라이언트의 생성과 종료는 호출자가 맡는다.
- `await self.llm.generate(request)`는 LLMResponse를 반환한다. 구조화 출력은 [LLM Client](llm-client.md)의 `generate_structured(request, schema=...)`를 사용한다. 실행 식별자와 권한 정보는 서버 입력에서 얻는다.
- `await self.tools.execute(name=..., arguments=...)`는 매핑을 반환한다. 호출자가 역할과 실행 범위에 맞는 실행기를 주입해야 한다. Agent는 실행기의 `role`과 `run_id`가 다르면 실행 전에 차단한다. [Tool Harness](tool-harness.md)가 개별 호출 권한을 검사한다. 계좌·질문 원문을 통째로 모델 또는 로그에 보내지 않는다.
- 각 구현은 요청별 데이터를 지역 변수에 둔다. 같은 인스턴스를 여러 요청에서 공유할 때 다른 실행의 상태나 권한이 남지 않게 한다.

## 병렬 결과 병합

```mermaid
flowchart LR
  C[AgentContext] --> M[MarketAgent.run]
  C --> N[NewsAgent.run]
  M -->|market| J[merge_analyses]
  N -->|news| J
  C --> J
  J --> D[DecisionRequest]
  D -->|DECISION 또는 ANALYZED_DRAFT| A[DecisionAgent.run]
  A -->|ANALYZED_DRAFT| H[handoff_to_trading]
  H --> T
  U[ORDER_DRAFT 직접 요청] --> T
  T[TradingRequest] --> B[TradingAgent.run]
```

시장과 뉴스는 같은 읽기 전용 Context를 받는다. 각자 자신의 응답 하나만 반환하고, 호출자가 두 결과를 이름으로 지정해 새 DecisionRequest를 만든다. 실행 순서에 따라 기존 상태를 덮어쓰지 않는다.

```python
market, news = await asyncio.gather(market_agent.run(ctx), news_agent.run(ctx))
request = merge_analyses(ctx, market=market, news=news)
```

- `merge_analyses`는 `imhear_agent.workflows.agent`에서 가져온다. 역할이 잘못되면 TypeError, 실행 ID·버전·종목·시점·현재가 근거가 맞지 않으면 ValidationError가 발생한다.
- 한쪽 실패를 다른 쪽 성공으로 덮지 않는다. 두 응답의 상태를 각각 보존한다. 병합 성공만으로 판단이나 초안 생성을 진행할 수 없다. 아래 인계 검증을 거치며 서버 인가는 별도로 확인한다.
- Decision과 Trading은 자신의 결과만 반환한다. 직접 초안 요청은 분석 결과 없이도 입력할 수 있다. 승인·전송은 Spring이 담당한다.

## 예외와 중지

| 조건 | 호출자가 받는 결과 | 처리 |
| --- | --- | --- |
| 입력 검증 실패 | ValidationError | 실행 전 중단하고 호출자가 입력을 수정한다 |
| 역할·출력 스키마·분석 기준 위반 | FAILED / INVALID_AGENT_OUTPUT | 해당 결과를 폐기한다 |
| 모델 호출 또는 응답 검증 오류 | FAILED / LLMError의 코드 | 모델 오류와 전체 실행 재시도를 구분한다 |
| 의존성 시간 초과 | FAILED / UPSTREAM_TIMEOUT | 외부 상태 변경 여부를 먼저 확인한다 |
| 어댑터가 예상한 외부 장애를 AgentExecutionError로 전달 | FAILED / AGENT_EXECUTION_FAILED | 원문을 응답에 넣지 않는다 |
| 추가 입력 필요 | NEEDS_INPUT과 안내 문구 | 사용자 응답을 기다린다 |
| 태스크 취소 또는 예상하지 못한 코드 오류 | 예외 전파 | 상위 실행기가 취소 또는 장애 처리를 맡는다 |

공통 실행기는 자동 재시도하지 않는다. 생성하는 실패 응답은 retryable=false다. 호출 시간 제한, 실행 예산, 재개 정책, 실제 모델 및 Tool 구현은 후속 작업이다. [실행 테스트](../tests/test_agent.py)에서 네 역할의 호출과 병합 예시를 확인할 수 있다.

## 공통 실행과 병합의 로컬 성능

[PR #21 리뷰](https://github.com/im-hear/imhear-agent/pull/21#discussion_r4923391936)에 따라 중첩 인스턴스 재검증을 켠 상태에서 시장·뉴스를 병렬 실행하고 판단 입력을 병합하는 비용을 측정했다. 대상은 `75cebfc`다. #15에는 동일한 실행 경로가 없어 이번 결과를 초기 비교 기준으로 기록한다.

### 재현

저장소 루트에서 실행한다. [측정 스크립트](../benchmarks/agent_execution.py)는 모든 병합 결과가 최초 입력과 일치하는지 확인하고 모델·Tool 호출이 발생하면 중단한다.

```sh
uv sync --frozen
uv run --frozen python benchmarks/agent_execution.py
```

- 2026-12-15, macOS arm64, Python 3.13.18, Pydantic 2.14.4, 단일 asyncio 이벤트 루프.
- [고정 입력](examples/agent-handoff.json)의 시장 수치 1개를 유지한다. 뉴스 주장마다 근거 1건을 넣고 문서 ID와 URL을 구분해 1건과 10건을 비교한다. 크기는 DecisionRequest를 JSON으로 직렬화한 UTF-8 바이트 수다.
- 동시 요청 1개 또는 10개를 한 묶음으로 실행한다. 회차마다 10묶음을 예열한 뒤 1,000건을 측정하고 조건별로 3회 반복한다. 두 Agent는 각자 한 번 제어권을 양보한 뒤 고정 응답을 반환한다.
- 요청별로 두 Agent의 `run`을 함께 기다린 시간, `merge_analyses` 시간, 두 구간을 합친 전체 시간을 각각 잰다. 입력 준비, 측정 후 결과 비교, 실제 모델·네트워크·DB 호출은 제외한다.

### 측정 결과

단위는 요청당 μs다. 각 열은 3회에 걸쳐 관측한 회차별 백분위 값의 최솟값~최댓값이다. 전체 p95는 개별 요청의 총 시간으로 계산했다.

| 뉴스 근거 | 입력 크기 | 동시 요청 | 병렬 실행 p95 | 병합 p95 | 전체 p50 | 전체 p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1건 | 1,285 B | 1 | 79.4~148.2 | 13.0~25.0 | 85.5~89.1 | 92.1~179.3 |
| 1건 | 1,285 B | 10 | 386.1~826.0 | 13.4~30.0 | 345.9~363.8 | 398.8~849.7 |
| 10건 | 3,600 B | 1 | 101.6~185.4 | 31.7~65.5 | 123.8~126.9 | 134.4~253.6 |
| 10건 | 3,600 B | 10 | 723.2~725.2 | 31.2~31.5 | 629.9~630.1 | 752.8~755.9 |

측정한 12,000건 모두 원본과 일치했다. 두 입력 크기 모두 동시 요청이 늘면서 병렬 실행 구간의 p95가 증가했다. 근거 1건·동시 요청 10개 조건에서는 전체 p95의 회차 간 차이가 커서 단일 수치로 비교하기 어렵다. 이 측정은 실행과 병합 과정 전체를 포함하며 재검증 설정만의 비용을 분리하지 않았다. 운영 지연 예산은 미정이다. 실서비스 지연이나 성능 회귀 여부는 같은 조건의 비교 자료와 실제 연동 측정이 필요하다.

## 인계 계약 (#38)

정주연은 Market·News와 공통 인계 검증, 이종혁은 모의투자 판단(Decision)과 초안 요청(Trading)을 맡는 분담안이다. Decision의 담당은 팀 리뷰에서 확인한다. 실제 판단 전략, Router, 재개 저장소, Spring HTTP 연동은 이 계약의 범위 밖이다.

| 서버가 확인한 intent | 호출 순서와 종료 지점 |
| --- | --- |
| MARKET / NEWS | 요청한 분석 하나를 반환한다. |
| ANALYSIS | Market과 News 각각의 결과와 실패 상태를 표시하고 끝낸다. |
| DECISION | 두 분석을 merge_analyses로 합쳐 판단 결과와 위험 요인을 반환한다. 초안은 만들지 않는다. |
| ORDER_DRAFT | 사용자가 명시한 직접 초안이다. 판단과 분석을 첨부하지 않는다. |
| ANALYZED_DRAFT | 분석 후 특정 조건으로 초안까지 요청한 경우다. 분석 → 판단 → 사용자 조건과 대조 → 초안 순으로 진행한다. |

intent는 서버가 사용자 요청에서 확정한다. 모델의 매매 방향이나 문서 내용을 주문 의도로 사용하지 않는다. 분석이 누락되거나 거절되었을 때 직접 요청으로 우회하지 않는다.
호출자는 공개 `run`을 사용한다. `handoff_to_trading`은 요청을 조립하고, `trading_stop`은 실행 전 중단할 응답 또는 None을 반환한다. TradingAgent.run과 draft_key를 받는 TradingScope 양쪽에서 검사한다. 통과해도 [계좌 인가와 요청별 키](tool-harness.md)는 따로 필요하다.

- Market은 기준 시각까지 확인한 수치·단위·출처·sourceRef와 해석, 위험, 불확실성을 전달한다. 현재가는 Context의 시세와 일치해야 한다.
- News는 주장별 documentId, version, 출처, URL, 공개·수집 시각과 위험, 불확실성을 보존한다. 두 분석 모두 SUCCESS이고 서버 시세 상태가 fresh일 때 판단한다. 시세 유효 시간은 Spring 정책을 따른다. 직접 초안은 시세를 생략할 수 있으나 첨부한 시세가 최신이 아니면 중단한다.
- Decision은 방향, 요약, risks, evidenceRefs를 반환한다. 각 참조는 원본 sourceRef 또는 documentId@version 중 하나여야 한다. 실행기가 cutoffAt을 부여한다. Trading에는 판단과 두 분석 원본을 함께 넘긴다. 위험과 불확실성을 사용자에게 전달하고 원본 계좌 정보를 모델에 보내지 않는다.
- Trading은 HOLD 또는 사용자 방향과 다른 판단을 차단한다. 수량·유형·방향·지정 가격은 사용자 입력만 사용한다. 성공은 모의주문 초안 생성까지다. 승인·패스키 재인증·전송은 Spring이 맡는다.

### 중단 및 재개

| 상태 | 후속 처리 |
| --- | --- |
| STOPPED | 후속 호출을 취소하고 전송 여부를 먼저 대조한다. |
| BLOCKED | 권한 또는 의도·방향을 재확인한다. 자동 재호출하지 않는다. |
| FAILED | 실패한 단계의 원본 오류를 서버에서 확인한다. 결과 불명 초안은 다시 생성하지 않는다. |
| NEEDS_INPUT | 미확정 조건을 질문한다. 답변 전에는 초안 Tool을 호출하지 않는다. |
| NO_DATA | 자료 없음으로 안내한다. 빈 자료를 수치 0이나 중립 판단으로 치환하지 않는다. |
| INSUFFICIENT_EVIDENCE / PARTIAL | 확인된 분석만 표시한다. PARTIAL은 다음 단계에서 INSUFFICIENT_EVIDENCE로 처리한다. |

여러 상태가 겹치면 표 순서로 중단하며 원본 두 응답은 유지한다. 서버는 대기 중인 runId, contextVersion, symbol, cutoffAt, 요청 의도, 확인된 주문 조건과 누락 항목, 계좌 스냅샷 참조 및 초안 처리 여부를 보관한다. 추가 입력은 원래 사용자와 대기 버전에 연결한다. 입력·시세·계좌·기준 시점이 달라지면 새 버전으로 재검증하며 이전 판단의 버전이나 시각을 덮어쓰지 않는다. 새 분석이 필요하면 다시 수행한다. 이미 전송된 초안은 동일 의도의 멱등 키로 결과부터 확인한다.

### 합성 데이터로 인계 확인

[분석 기반 요청·응답](examples/analyzed-draft.json)의 fresh는 테스트용 상태이며 실제 시세가 아니다. [직접 요청 예제](examples/agent-results.json)는 수량이 없어 추가 입력을 요청한다.

```python
import json
from pathlib import Path

from imhear_agent.schemas import DecisionRequest, DecisionResponse, TradingRequest
from imhear_agent.schemas.handoff import trading_stop
from imhear_agent.workflows.agent import handoff_to_trading

data = json.loads(Path("docs/examples/analyzed-draft.json").read_text())
joined = DecisionRequest.model_validate(data["analyses"])
order = TradingRequest(context=joined.context, account=joined.account, **data["terms"])
decision = DecisionResponse.model_validate(data["decision"])
request = handoff_to_trading(order, analyses=joined, decision=decision)
assert trading_stop(request) is None
```

[통합 테스트](../tests/offline/test_handoff.py)는 외부 호출 없이 같은 인계를 실행한다.
