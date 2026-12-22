# Agent 독립 실행 가이드

Decision과 Trading 담당자는 다른 Agent나 GMS, Spring, DB, LangGraph 없이 요청과 응답 계약을 검증할 수 있다.
저장소 루트에서 개발 의존성을 설치한 뒤 아래 명령을 실행한다. API 키나 실행 중인 서버는 필요 없다.

```sh
uv run --frozen pytest -q tests/offline
uv run --frozen pytest -q tests/offline/test_decision.py
uv run --frozen pytest -q tests/offline/test_trading.py
uv run --frozen pytest -q tests/offline/test_scenarios.py
```

이미 가상환경이 준비돼 있다면 해당 환경에서 `python -m pytest -q tests/offline`으로도 실행할 수 있다.
처음 의존성을 설치할 때는 패키지 다운로드가 필요할 수 있다.

## 내 Agent에 연결하기

[Decision 예제](../tests/offline/test_decision.py)와 [Trading 예제](../tests/offline/test_trading.py)는
공통 Agent의 `run`을 호출한다. 새 테스트를 `tests/offline/test_my_agent.py`에 두면
[공통 fixture](../tests/offline/conftest.py)가 자동으로 적용된다. 다음 예제의 클래스를 개발 중인 구현으로 교체한다.

```python
import asyncio

from .test_decision import SampleDecision
from .test_trading import SampleTrading


def test_my_decision(judgment_request, decision_llm, decision_tools):
    agent = SampleDecision(llm=decision_llm, tools=decision_tools)
    reply = asyncio.run(agent.run(judgment_request))
    assert reply.status == "SUCCESS"


def test_my_trading(trading_request, mock_llm, tool_executor):
    agent = SampleTrading(llm=mock_llm, tools=tool_executor)
    reply = asyncio.run(agent.run(trading_request))
    assert reply.result.draft_id == "mock-draft"
```

| fixture | 제공하는 값 |
| --- | --- |
| `agent_context` | 기본 분석 요청의 공통 기준 시각, 종목, 합성 시세 |
| `judgment_request` | 판단 실행용 DECISION 요청 및 fresh 상태를 모사한 합성 시세 |
| `decision_request` | 동일한 실행 ID와 기준 시각으로 검증한 시장·뉴스 분석 결과 |
| `decision_llm`, `decision_tools` | 예시 근거를 참조하는 고정 HOLD 응답 1개와 직접 호출 권한이 없는 실행기 |
| `trading_request` | 보유량 3주, 주문 가능 금액 100000.00원, 모의 매수 2주 요청 |
| `mock_llm`, `tool_executor` | check_order 호출 응답 1개와 모의 조회·초안 핸들러를 등록한 #18 실행기 |

각 테스트마다 응답 큐, 호출 기록, Registry를 새로 만든다. 분석과 주문 요청은 실행 ID가 다르므로 실행기를 섞어 쓰면 차단된다.
기본 모델 응답을 소진하면 추가 호출이 실패한다. 여러 단계가 필요하면 [MockLLMClient](llm-client.md)에 순서대로 응답을 제공한다.

## 분석 시나리오

[시나리오 생성 함수](../tests/offline/scenarios.py)는 [공통 예제](examples/agent-handoff.json)를 매번 읽어 새 요청을 검증한다.
예를 들어 `from .scenarios import analysis` 후 `analysis("up", "negative")`를 호출하면 상승 자료와 계약 해지 공시가 함께 들어온다.

| 인자 | 예상 결과 |
| --- | --- |
| market = normal | SUCCESS, 출처 fixture인 sample 시세와 동일한 가격 근거 |
| market = up / down / flat | SUCCESS, 합성 등락률 +2.0% / -2.0% / 0% |
| market = stale / unverified | INSUFFICIENT_EVIDENCE, 이전 날짜 시세 / 제공 시각 미확인 |
| market = failed / insufficient | FAILED(QUOTE_FAILED) / INSUFFICIENT_EVIDENCE, 시세 없음 |
| news = positive / negative | SUCCESS, 신규 계약 doc-1@1 / 계약 해지 doc-2@1 |
| news = empty / failed | NO_DATA / FAILED(SEARCH_FAILED) |

기본 조합은 normal과 positive다. 다른 문서로 변경하면 모델 응답의 evidenceRefs도 해당 자료에 맞춰 준비한다.
예제의 HOLD는 기본 자료 전달을 확인하기 위한 고정 응답이다. 시나리오별 투자 판단은 담당 Agent에서 별도로 검증한다.

## 주문 시나리오

기본 입력은 [합성 주문 예제](examples/agent-results.json)에서 만든다.
테스트에 `@pytest.mark.parametrize("trading_request", ["missing_side"], indirect=True)`를 붙이면
같은 요청에 맞는 실행기도 함께 생성된다. [모의 도구](../tests/offline/harness.py)는 외부 저장소를 사용하지 않는다.

| 입력 또는 실패 주입 | 예상 결과 | 초안 호출 수 |
| --- | --- | --- |
| ready | 시장가 2주 모의 초안 SUCCESS | 1 |
| limit | 지정가 35000원 2주 모의 초안 SUCCESS | 1 |
| denied | BLOCKED, ACCOUNT_DENIED | 0 |
| missing_side / missing_quantity / missing_type / missing_price | NEEDS_INPUT, LLM과 Tool 호출 없음 | 0 |
| `trading_tools(trading_request, fail=ToolName.CHECK_ORDER)` | FAILED, TOOL_FAILED | 0 |
| `trading_tools(trading_request, fail=ToolName.CREATE_DRAFT)` | FAILED, DRAFT_OUTCOME_UNKNOWN | 1 |

이 예제에서는 접근 거부를 계좌 정보가 없는 요청으로 표현한다. 실제 서버 인가 정책은 Spring 연동 시 검증한다.
금액 조회는 테스트 전용이며 초안은 합성 Spring v1 응답으로 [주문 조건 매핑](agent-schemas.md)을 검증한다. 주문 가능 금액을 계산하거나 승인·체결하지 않는다.
초안 응답 실패 시 재시도하지 않는다. 상세 처리는 [Tool Harness](tool-harness.md)를 참고한다.

## 검증 범위

- 테스트 데이터는 합성 값이며 실제 계좌 번호, 개인 식별 정보, 인증키를 사용하지 않는다. 문서 URL은 근거 필드로만 사용한다.
- 테스트 중 Python 소켓의 DNS 조회, 직접 연결과 UDP 전송을 차단한다. Windows의 asyncio 내부 통신을 위해 `socketpair()` 생성 중 해당 스레드의 루프백 연결만 예외로 둔다. 로컬 Spring·DB 직접 연결은 계속 차단한다. 별도 프로세스나 네이티브 SDK의 통신까지 격리하는 장치는 아니다.
- 누락된 문서 근거, 실행 ID 및 계좌 종목 불일치, 동시 실행 시 호출 기록 분리를 검증한다.
- Darwin arm64, Python 3.13.18, Pydantic 2.14.4에서 `pytest -q tests/offline`을 3회 반복해 매회 21건이 0.02초에 통과했다. 이는 테스트 실행 시간이다. 운영 코드와 실행 경로에는 변경이 없다.
