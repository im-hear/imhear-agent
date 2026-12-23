# 시장 분석 Agent (#43)

서버에서 확정한 종목과 기준 시각을 담은 AgentContext를 전달한다. [Spring 설정](spring-quote.md)과 [모델 설정](llm-provider.md)을 사용한다.
아래 예제의 client와 llm은 호출자가 열고 닫는 SpringMarketClient와 LLMClient다.

```python
from imhear_agent.workflows.market.analysis import analyze_market
from imhear_agent.workflows.market.evidence import Horizon


async def analyze(context, client, llm):
    pinned, market = await analyze_market(context, client=client, llm=llm, horizon=Horizon.RECENT)
    return pinned, market
```

기존 quote가 없으면 get_quote로 한 번 조회하고 새 Context에 고정한다. 이미 고정된 quote는 다시 읽지 않는다.
원본을 수정하지 않으므로 News에 전달할 때와 `merge_analyses(pinned, market=market, news=news)`에서 반환된 pinned를 사용한다.
MarketAnalysisAgent.run을 직접 사용하면 호출자가 시세를 미리 고정해야 한다.

## 기간과 수치

호출자가 목적에 따라 horizon을 지정한다. 질문에서 기간을 추출하는 Router는 포함하지 않는다.
KST 기준으로 진행 중인 달력 구간을 제외하고 get_chart를 한 번 호출한다.

| 선택 | 봉 | 기간 |
| --- | --- | --- |
| RECENT (기본) | DAY | 어제까지 30일 |
| QUARTER | WEEK | 직전 일요일까지 13주 |
| YEAR | MONTH | 직전 월말까지 12개월 |

- 현재가는 fresh인 경우에만 사용한다. 전일 대비 수치는 AVAILABLE일 때만 포함한다. quoteSnapshotId와 시세 asOf를 보존한다.
- partial 또는 inProgress인 봉을 제외한 뒤 최소 두 봉이 있어야 비교한다. 누락된 날짜는 채우지 않는다.
- 기간 등락률은 첫 관측 종가 대비 마지막 관측 종가의 변화율이다. 고가와 저가는 비교 대상 전체에서 찾는다.
- 거래량은 첫 봉과 마지막 봉의 거래량을 각각 관측 일수로 나눈 일평균 기준이다. 첫 거래량이 0이면 변화율을 생략한다. 백분율은 Decimal로 계산해 소수 둘째 자리까지 반올림한다.
- 차트 sourceRef는 dataset, 종목, 봉 단위, 첫 시작일과 마지막 종료일로 구성한다. asOf는 근거 봉의 가장 늦은 fetchedAt이며 시세 체결 시각과 구분한다. 전체 거래일 수집 여부는 미확인으로 표시한다.

## 해석과 실패 처리

모델에는 숫자 근거, 계산된 방향, 허용된 강조 항목과 위험 후보만 전달한다. 사용자 질문 원문이나 계좌 정보는 전송하지 않는다.
모델이 고른 핵심 관찰을 첫 문장에 놓고 검증된 문구로 해석 및 위험을 표시한다. 매매 판단이나 주문은 수행하지 않는다.

| 상태 | 기준 |
| --- | --- |
| SUCCESS | 현재가 등락 및 기간·거래량 비교 가능, 모델 선택 검증 완료 |
| PARTIAL | 일부 조회 장애 또는 자료 누락이 있지만 전일 또는 기간 비교 가능. Decision 단계에서는 근거 부족으로 중단 |
| INSUFFICIENT_EVIDENCE | 장애 없이 비교 근거 부족. 모델 호출 생략 |
| FAILED / BLOCKED | 유효하지 않은 출처·시각·응답, 권한 거절, 모델 오류 또는 장애로 비교 불가 |

## 검증

```sh
uv run --frozen pytest -q tests/offline/test_market_analysis.py tests/offline/test_market_evidence.py
uv run --frozen python benchmarks/market.py
```

MockTransport와 MockLLMClient로 22개 일봉을 처리했다. macOS arm64, Python 3.13에서 30회 예열 후 300회 순차 실행을 3회 반복했다.
p50/p95는 각각 1.62/2.81, 1.66/2.75, 1.63/2.30ms였다. 매번 현재가·차트·모델 각 1회 호출을 검사한다. 외부 지연은 포함하지 않는다.

다음 검증은 유료 모델을 1회 호출할 수 있다. 005930의 fresh 시세와 전일 종가, 완료된 일봉 두 개 이상, 양의 첫 거래량이 있는 Spring 환경이 필요하다.
고정 시계로 검증할 때는 MARKET_CUTOFF에 UTC 오프셋이 있는 기준 시각을 지정한다.

```sh
RUN_MARKET_LLM=1 uv run --frozen --env-file .env pytest -qs tests/live_market.py --log-cli-level=INFO
```

로컬 Spring 컨트롤러·서비스에 합성 저장소와 고정 시각을 주입해 GMS와 연동했다. 최종 1회 1,311ms, 입력 399토큰, 출력 11토큰이다.
운영 저장소와 실시간 수집, 반복 부하, 모델 품질 평가는 포함하지 않았다.

## 질문 분류 (#50)

기존 질문 분류기의 MARKET에서 단순 현재가는 QUOTE, 추세는 TREND로 구분한다.
한 달·3개월·1년은 recent·quarter·year에 대응하고 기간 없는 추세는 recent로 처리한다.
기본 6개 종목과 별칭을 지원하며, 현대글로비스(086280)는 시장 조회 전용으로 추가 지원한다.
종목 충돌, 복수 기간, 지원하지 않는 기간에는 다시 묻는다.

## 내부 시장 분석 API (#51)

Spring에서만 POST /internal/v1/market/analysis 요청을 보내며 Agent-Token 헤더를 AGENT_INTERNAL_TOKEN과 대조한다.
두 서비스에 동일한 서버 전용 값을 주입한다. AGENT에는 SPRING_MARKET_BASE_URL과 LLM_*도 설정한다.

```json
{"symbol":"005930","query":"삼성전자 최근 한 달 동안 주가 흐름은 어때?"}
```

- SUCCESS / PARTIAL에는 symbol, answer, horizon, sourceRef, asOf가 있다. sourceRef는 차트 데이터셋·종목·봉·관측 구간, asOf는 해당 봉들의 최신 수집 시각이다.
- 기간 비교가 불가능하면 INSUFFICIENT_EVIDENCE, 질문 범위를 다시 확인해야 하면 CLARIFY로 응답한다. 두 경우 차트 근거는 null이다.
- 인증 실패 401, 계약 위반 422, 의존성 실패 502, 설정 누락 503, 전체 실행 한도 25초 초과 504. 재시도하지 않는다.
- 단순 현재가는 기존 Spring 조회를 유지한다. 사용자 원문을 모델에 보내지 않는다.
