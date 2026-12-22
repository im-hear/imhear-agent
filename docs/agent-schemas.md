# Agent 공통 입출력 계약

[#15](https://github.com/im-hear/imhear-agent/issues/15)에서 정의한 Python 내부 계약이다. FastAPI 경로와 모델 호출은 아직 없다. 정주연이 공통 계약과 분석 결과를 제공한다. 모의주문 조건은 [#36](https://github.com/im-hear/imhear-agent/issues/36)에서 Spring v1 초안 계약에 맞췄다.

## 예시 실행

저장소 루트에서 `uv sync --frozen` 후 아래 코드를 `uv run python`으로 실행한다. 예시는 모두 합성 데이터다.

```python
from pathlib import Path
from imhear_agent.schemas import DecisionRequest

payload = Path("docs/examples/agent-handoff.json").read_bytes()
request = DecisionRequest.model_validate_json(payload)
print(request.market.status, request.news.status)
assert request.context.symbol == "005930"
assert DecisionRequest.model_validate_json(request.model_dump_json()) == request
```

[분석 입력과 출력](examples/agent-handoff.json)은 파일 전체가 DecisionRequest 한 건이다.
[판단 결과와 초안 요청](examples/agent-results.json)은 각각 별도로 읽는 예시 모음이다. 첫 실행의 HOLD와 두 번째 실행의 직접 초안 요청은 별개다.

| 단계 | 입력 | 출력 |
| --- | --- | --- |
| 요청 수신 | AgentRequest는 사용자 질문 `query`만 받는다 | 서버가 의도와 종목을 확인해 AgentContext를 조립한다 |
| 시장 | AgentContext (`context`) | MarketResponse (`market`) |
| 뉴스·공시 | 같은 AgentContext | NewsResponse (`news`) |
| 판단 | DecisionRequest에 두 응답을 실패 상태까지 포함한다 | DecisionResponse (`decision`) |
| 모의주문 초안 | TradingRequest (`tradingRequest`) | TradingResponse (`tradingResponse`) |

## 입력과 출처

- JSON은 camelCase로 출력한다. Python에서는 snake_case로 생성할 수도 있다. 미정의 필드와 알 수 없는 상태값을 거부한다. `model_json_schema()`로 구조를 확인하고 필드 간 제약은 Pydantic 검증을 통과해야 한다.
- AgentContext는 단일 KRX 종목이 정해진 이후 사용한다. 종목 미확정 시 먼저 되묻는다. `symbol`은 앞자리 0을 포함한 숫자 6자리다. `intent`는 MARKET, NEWS, ANALYSIS, DECISION, ORDER_DRAFT, ANALYZED_DRAFT 중 하나다. [의도별 실행 범위](agent-execution.md#인계-계약-38)를 따른다.
- 서버가 부여하는 `runId`는 실행 식별자, `contextVersion`은 해당 실행의 분석 입력 버전이다. 분석 시점이나 스냅샷을 교체하면 새 버전을 사용한다. 분석 결과를 넘길 때 두 값과 종목이 모두 일치해야 한다. 사용자 인증과 소유권 검사는 서버 책임이며 이 ID들로 권한을 부여하지 않는다.
- 시각은 UTC 또는 오프셋을 포함한 ISO 8601 문자열이다. `cutoffAt`과 같은 시각까지 허용한다. 이후의 시세 발생·수신, 계좌 조회 기준, 시장 수치, 문서 공개·수집 시각은 거부한다.
- `quote`는 생략 또는 null이 가능하다. Spring의 eventId를 quoteSnapshotId로 매핑한다. price는 1~12자리 양의 원화 정수 문자열이다. fresh, stale, sample은 asOf가 필수다. unverified는 asOf가 null이고 receivedAt으로 대체하지 않는다. future는 분석에서 제외한다. 지연 판단은 Spring이 담당한다.
- `previousCloseStatus`가 `AVAILABLE`이면 전일 종가·기준일과 등락금액·등락률·방향이 모두 필요하다. 이전 응답에서 상태가 생략된 경우도 허용하며 등락값은 null로 유지한다. [시세 계약](spring-quote.md)을 참고한다.
- 시장 facts는 1개 이상이며 값은 정확한 십진 문자열로 보존한다. 계산 시 Decimal을 사용한다. 현재가는 이름 `price`로만 표현하고 DecisionRequest에서 원본 값·단위·출처·참조 ID·시각을 대조한다. 다른 지표의 산식과 근거는 제공자가 검증한다.
- 뉴스 claims마다 최소 한 건의 원문을 연결한다. 원문 URL은 HTTP(S) 형식만 검증한다. 검색 결과와의 일치 여부와 허용 도메인은 검색 계층에서 확인한다. 판단의 evidenceRefs에는 시장 sourceRef 또는 `documentId@version`을 넣고 실제 인용 검증은 결과를 소비할 때 수행한다.

## 상태와 오류

모든 응답에 runId, contextVersion, symbol, status가 필요하다. 아래 표에 없는 result와 error는 생략하거나 null로 둔다. message는 추가 사용자 안내다.

| status | 필수 항목 | 의미 |
| --- | --- | --- |
| SUCCESS | result | 정상 결과. HOLD도 정상 판단이다 |
| PARTIAL | result, error | 일부 근거만 검증됨 |
| NO_DATA | message | 정상 조회했으나 데이터 없음 |
| INSUFFICIENT_EVIDENCE | message | 자료가 판단을 뒷받침하지 못함 |
| NEEDS_INPUT | message | 사용자가 보완할 조건을 질문 |
| BLOCKED | error | 권한 또는 조건 미충족 |
| FAILED | error | 실행 실패. 결과 모음의 failure 참조 |
| STOPPED | 없음 | 실행 중지 |

error에는 대문자 코드 code, 공개 가능한 설명 detail, 재시도 가능 여부 retryable이 필요하다. 원문 예외나 계좌 정보를 담지 않는다. retryable만으로 초안을 재요청하지 않는다.

## Decision·Trading 연동 검토 항목

- account는 판단·초안 입력에서만 선택적으로 제공한다. Spring이 허용한 해당 종목의 주문 가능 원화 금액(0 이상 십진 문자열)과 보유 수량(0 이상 정수), 기준 시각, 스냅샷 ID만 사용한다. 미제공은 잔고 0을 뜻하지 않는다. 권한 거부는 BLOCKED로 전달한다. 계좌 원문이나 전체 요청을 로그·프롬프트에 넣지 않는다.
- 직접 초안 요청에는 analyses와 decision을 넣지 않는다. 분석 기반 초안은 원래 DecisionRequest를 analyses에, 검증된 DecisionResponse를 decision에 담는다. 판단의 runId, contextVersion, symbol, cutoffAt과 원본 분석의 전체 Context 및 계좌 스냅샷이 일치해야 한다. 예전 cutoffAt 없는 판단은 읽을 수 있지만 초안에 사용할 수 없다. BUY, SELL, HOLD 판단으로 주문 의도나 조건을 채우지 않는다.

### 모의주문 입력 및 결과 (#36)

| 필드 | TradingRequest / Draft | Spring 초안 본문 |
| --- | --- | --- |
| symbol | 요청의 context와 응답의 최상위 symbol | 6자리 문자열 |
| side | BUY 또는 SELL | 동일 |
| quantity | 1~999999999999 정수. 문자열, 실수, bool 거부 | 십진 문자열 |
| orderType | LIMIT 또는 MARKET | 동일 |
| limitPrice | 지정가만 1~12자리 양의 원화 정수 문자열. 공백, 부호, 선행 0, 소수점 금지 | 시장가 요청에서는 생략 |

1. 잘못된 값이나 시장가와 지정 가격의 동시 입력은 Pydantic 검증에서 거부한다.
2. 누락 또는 null은 미확정으로 둔다. 기존 요청에 주문 유형이 없어도 읽을 수 있다. 가격만으로 유형을 추론하지 않는다.
3. Trading 구현은 LLM과 Tool을 호출하기 전에 `request.input_prompt()`를 확인한다. 질문이 있으면 같은 실행 범위의 `NEEDS_INPUT`과 해당 메시지를 반환한다. 방향, 수량, 유형, 지정가 순으로 필요한 조건을 묻는다.
4. [변환 함수](../src/imhear_agent/clients/drafts.py)의 `draft_body`는 미완성 요청을 거부한다. 계좌 소유권, 사용자 의도, 승인 여부를 검사하는 함수가 아니다. 계좌 경로, 인증, 멱등 키는 호출 측에서 별도로 관리한다.
5. `parse_draft`는 Spring v1의 DRAFT 상태와 요청 종목·방향·유형·가격·수량이 일치할 때만 draftId와 주문 조건을 반환한다. 계좌 식별자, 추정 금액, 인증 정보는 결과에 넣지 않는다. 불일치 시 결과를 확정하거나 초안을 자동 재요청하지 않는다.

기존 성공 결과 소비자는 `orderType`과 지정가의 `limitPrice`를 함께 지원해야 한다. 주문 유형이 없는 이전 성공 결과는 재사용하지 않는다. TradingResponse의 SUCCESS는 초안 생성만 의미하며 승인 및 전송은 Spring에서만 처리한다.

```python
import json
from pathlib import Path
from imhear_agent.clients.drafts import draft_body, parse_draft
from imhear_agent.schemas import TradingRequest

raw = json.loads(Path("docs/examples/agent-results.json").read_text())["tradingRequest"]
assert TradingRequest.model_validate(raw).input_prompt() == "몇 주를 원하시나요?"
request = TradingRequest.model_validate({**raw, "quantity": 2})
body = draft_body(request)
assert body == {"symbol": "005930", "side": "BUY", "orderType": "MARKET", "quantity": "2"}
draft = parse_draft(request, {**body, "version": 1, "status": "DRAFT", "draftId": "mock-1"})
assert draft.quantity == 2 and draft.limit_price is None
```

## 검증

`uv run pytest tests/test_schemas.py`로 예시의 왕복 변환과 실패 조건을 검증한다.
새 계약의 단일 요청 검증 비용을 확인하려면 아래 명령을 사용한다. 파일 읽기는 측정에서 제외한다. 운영 성능 예산은 미정이다.

```sh
uv run python -m timeit -n 1000 -r 5 -s 'from pathlib import Path; from imhear_agent.schemas import DecisionRequest; data = Path("docs/examples/agent-handoff.json").read_bytes()' 'DecisionRequest.model_validate_json(data)'
```
