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


data = json.loads(Path("docs/examples/agent-results.json").read_text())
request = TradingRequest.model_validate(data["tradingRequest"])
agent = ExampleTrading(llm=AsyncMock(), tools=AsyncMock())
response = asyncio.run(agent.run(request))
assert response == TradingResponse.model_validate(data["tradingResponse"])
print(response.status, response.message)
```

### 의존성 주입

- 생성자에 `llm`과 `tools`를 키워드로 전달한다. 실제 클라이언트의 생성과 종료는 호출자가 맡는다.
- `await self.llm.generate(prompt=...)`는 문자열을 반환한다. 구조화 응답은 해당 역할의 스키마로 파싱해 반환한다. 실행 식별자와 권한 정보는 서버 입력에서 얻는다.
- `await self.tools.execute(name=..., arguments=...)`는 매핑을 반환한다. 호출자가 역할과 실행 범위에 맞는 실행기를 주입해야 한다. Protocol 자체가 권한을 검사하지 않는다. 계좌·질문 원문을 통째로 모델 또는 로그에 보내지 않는다.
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
  D --> A[DecisionAgent.run]
  T[TradingRequest] --> B[TradingAgent.run]
```

시장과 뉴스는 같은 읽기 전용 Context를 받는다. 각자 자신의 응답 하나만 반환하고, 호출자가 두 결과를 이름으로 지정해 새 DecisionRequest를 만든다. 실행 순서에 따라 기존 상태를 덮어쓰지 않는다.

```python
market, news = await asyncio.gather(market_agent.run(ctx), news_agent.run(ctx))
request = merge_analyses(ctx, market=market, news=news)
```

- `merge_analyses`는 `imhear_agent.workflows.agent`에서 가져온다. 역할이 잘못되면 TypeError, 실행 ID·버전·종목·시점·현재가 근거가 맞지 않으면 ValidationError가 발생한다.
- 한쪽 실패를 다른 쪽 성공으로 덮지 않는다. 두 응답의 상태를 각각 보존한다. 병합 성공만으로 판단이나 초안 생성을 진행할 수 없다. 후속 워크플로우에서 근거와 사용자 의도, 권한을 확인한다.
- Decision과 Trading은 자신의 결과만 반환한다. 직접 초안 요청은 분석 결과 없이도 입력할 수 있다. 승인·전송은 Spring이 담당한다.

## 예외와 중지

| 조건 | 호출자가 받는 결과 | 처리 |
| --- | --- | --- |
| 입력 검증 실패 | ValidationError | 실행 전 중단하고 호출자가 입력을 수정한다 |
| 역할·출력 스키마·분석 기준 위반 | FAILED / INVALID_AGENT_OUTPUT | 해당 결과를 폐기한다 |
| 의존성 시간 초과 | FAILED / UPSTREAM_TIMEOUT | 외부 상태 변경 여부를 먼저 확인한다 |
| 어댑터가 예상한 외부 장애를 AgentExecutionError로 전달 | FAILED / AGENT_EXECUTION_FAILED | 원문을 응답에 넣지 않는다 |
| 추가 입력 필요 | NEEDS_INPUT과 안내 문구 | 사용자 응답을 기다린다 |
| 태스크 취소 또는 예상하지 못한 코드 오류 | 예외 전파 | 상위 실행기가 취소 또는 장애 처리를 맡는다 |

공통 실행기는 자동 재시도하지 않는다. 생성하는 실패 응답은 retryable=false다. 호출 시간 제한, 실행 예산, 재개 정책, 실제 모델 및 Tool 구현은 후속 작업이다. [실행 테스트](../tests/test_agent.py)에서 네 역할의 호출과 병합 예시를 확인할 수 있다.
