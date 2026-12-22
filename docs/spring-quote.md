# Spring 현재가·차트 조회 (#28, #35)

Market Agent가 사용하는 조회 경로는 `get_quote` → `SpringMarketClient` → `GET /api/v1/quotes/{symbol}`이다.
Spring이 저장소 선택과 신선도 판정을 담당한다. Agent에는 증권사 키나 저장소 접속 정보가 필요 없다.

## 설정과 실행

로컬 `.env`에 다음 항목을 추가하고 프로세스 환경에 로드한다. URL에는 API 경로, 인증 정보, 쿼리를 넣지 않는다.

```dotenv
SPRING_MARKET_BASE_URL=http://127.0.0.1:8080
SPRING_MARKET_TIMEOUT_SECONDS=5
```

앱 시작 시 클라이언트를 열어 재사용하고 종료 시 `aclose()`를 호출한다. 아래는 단일 실행 예다.
실행기는 확정된 종목과 실행 ID를 바인딩하므로 요청마다 새로 만든다.

```python
from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.schemas import AgentContext
from imhear_agent.tools.quote import QuoteOutput, market_executor


async def lookup(context: AgentContext):
    async with SpringMarketClient(MarketSettings.from_env()) as client:
        tools = market_executor(client, context)
        outcome = await tools.run({"name": "get_quote", "arguments": {"symbol": context.symbol}})
        if outcome.status == "SUCCESS":
            return outcome.status, QuoteOutput.model_validate(outcome.result).quote
        return outcome.status, outcome.error
```

모델 요청에는 `tools.registry.definitions(tools.role)`을 전달한다. 모델이 반환한 호출은
`await tools.execute(name=call.name, arguments=call.arguments)`로 검증한다.
성공한 경우에만 결과를 원래 호출 ID와 연결해 후속 메시지로 보낸다.
그 외에는 `ToolCallError`를 공통 Agent 실행기가 처리한다. [Tool Harness](tool-harness.md) 참조.

## 시세 사용 기준

- 입력은 6자리 종목코드 하나다. 다른 종목, URL 등 추가 인자, 권한 밖 호출은 HTTP 요청 전에 거절한다.
- Spring v1의 `eventId`를 `quoteSnapshotId`로 매핑한다. 가격 문자열, KRW, 종목, dataset, source, asOf, receivedAt, status를 보존한다.
- 조회 성공과 최신 시세 여부는 별개다. **fresh만 최신 가격으로 사용한다.** stale은 지연 표시를 유지한다. unverified의 asOf는 null로 두며 수신 시각으로 채우지 않는다.
- future는 거절한다. sample은 재현 테스트에서만 `allow_sample=True`로 허용한다.
- Tool은 Context를 수정하지 않는다. 기준 시각 이후의 시세나 이미 고정한 스냅샷과 다른 결과는 거절한다. 분석 시작 전에 시세를 고정하려면 먼저 `client.get_quote(symbol)`로 조회하고 상태를 확인한 뒤 기준 시각과 함께 Context를 검증한다.
- 시세 미수신(404, `QUOTE_NOT_FOUND`)은 `NO_DATA`로 전달한다. 가격을 추정하거나 0으로 채우지 않는다.
- 400은 `INVALID_TOOL_INPUT`, 잘못된 시세는 `INVALID_TOOL_OUTPUT`, 408·504 및 시간 초과는 `TOOL_TIMEOUT`, 저장소 장애(503)와 연결 실패는 `TOOL_FAILED`다. 자동 재시도와 리다이렉트는 없다.
- 실행 로그는 실행 ID, 도구명, 소요 시간, 상태와 오류 코드만 남긴다. 클라이언트 생성 시 프로세스의 httpx INFO 로그에서 시세 조회 URL을 필터링한다.

## 전일 대비 등락

`previousCloseStatus=AVAILABLE`일 때만 `previousClose`, `previousCloseDate`, `changeAmount`, `changeRate`, `direction`을 함께 사용한다.
기준일은 KST 시세일보다 앞서야 한다. 가격과 등락금액은 원 단위 문자열이며 등락률은 전일 종가 대비 백분율을 소수 둘째 자리까지 반올림한다.
방향은 등락금액의 부호로 결정한다. 예를 들어 69,000원에서 70,000원이 되면 `"1000"`, `"1.45"`, `UP`이다.
`MISSING`, `UNAVAILABLE`, `INVALID`, `NOT_APPLICABLE` 또는 이전 응답의 상태 생략 시 다섯 값은 null이다. 보합으로 해석하지 않는다.

## 일봉·주봉·월봉

동일한 `market_executor(client, context)`에서 다음과 같이 호출한다.

```python
from imhear_agent.tools.chart import ChartOutput

outcome = await tools.run(
    {
        "name": "get_chart",
        "arguments": {
            "symbol": context.symbol,
            "interval": "WEEK",
            "start": "2026-12-01",
            "end": "2026-12-08",
        },
    }
)
if outcome.status == "SUCCESS":
    chart = ChartOutput.model_validate(outcome.result).chart
```

- Spring `GET /api/v1/charts/{symbol}`에 `interval`(DAY, WEEK, MONTH), `start`, `end`를 전달한다. 날짜는 YYYY-MM-DD이며 양 끝을 포함해 최대 3,660일이다. Context의 종목과 일치해야 하며 종료일은 KST 기준 cutoffAt 당일까지다.
- `live-kiwoom-paper` 또는 `live-kiwoom-real`의 `kiwoom-rest-daily` 원화 비수정주가만 받는다. 고정된 시세와 dataset이 다르거나 봉 하나라도 fetchedAt이 cutoffAt 이후면 전체를 거절한다.
- bars는 시간순이며 OHLC는 양의 정수 문자열, volume은 0 이상의 정수다. 주는 월~일, 월은 1일~말일이다. partial은 요청 경계로 잘렸다는 뜻이며 inProgress는 Spring이 진행 중으로 판단한 봉이다. 두 상태는 그대로 반환한다.
- observedDays는 실제 관측일 수다. coverage가 unknown이고 status가 provisional이므로 빈 날짜를 채우거나 완전한 거래일 집합으로 간주하지 않는다. 빈 bars는 NO_DATA다. 잘못된 봉은 INVALID_TOOL_OUTPUT이고 503은 TOOL_FAILED다. 응답 한도는 차트 2 MiB, 현재가 64 KiB다.

005930 일봉이 존재하는 기간을 지정해 실제 Spring의 세 집계 단위를 확인한다. 모델 호출은 없다.

```sh
SPRING_CHART_START=2026-12-01 SPRING_CHART_END=2026-12-08 uv run --frozen --env-file .env pytest -qs tests/live_quote.py -k test_spring_chart
```

## 검증

```sh
uv run --frozen pytest -q
uv run --frozen python benchmarks/quote.py
uv run --frozen python benchmarks/chart.py
```

아래 두 명령은 별도 실행한다. Spring에 005930 시세가 있어야 한다. 저장소가 비활성인 경우 503이 발생할 수 있다.
두 테스트 모두 replay를 허용한다. 두 번째 명령은 [모델 설정](llm-provider.md)이 필요하며 실제 모델 호출 한 번에 크레딧이 소모된다. 설정 누락 시 테스트가 건너뛰어지므로 통과 건수를 확인한다.

```sh
uv run --frozen --env-file .env pytest -q -s tests/live_quote.py -k test_spring_quote
RUN_QUOTE_LLM=1 uv run --frozen --env-file .env pytest -q -s tests/live_quote.py
```

로컬 검증에서는 실제 Spring 컨트롤러와 서비스에 임시 저장소를 주입했다. 합성 replay 시세의 가격과 eventId가 일치했고 미수신과 장애는 각각 NO_DATA와 FAILED였다.
GMS gpt-4.1-mini가 생성한 호출로 같은 Spring 경로를 검증했다(입력 115, 출력 15토큰, 모델 응답 1,223ms).
후속 메시지 전달은 Mock LLM으로 검증했다. 실시간 거래소 수집 및 Redis·MySQL 전환은 검증 범위 밖이다.

## 기존 현재가 성능 측정 (#28)

Darwin arm64, Python 3.13.18, Pydantic 2.14.4, HTTPX 0.29.0. 각 칸은 3회 측정한 p50/p95다.

| 경로 | 1회 | 2회 | 3회 |
| --- | --- | --- | --- |
| 로컬 Spring 왕복과 Client 변환 (ms) | 4.20/5.73 | 3.17/4.95 | 2.57/4.15 |
| get_quote 전체, MockTransport (µs) | 184.4/240.7 | 209.0/275.1 | 183.1/250.7 |
| 기존 문서 Tool 동시 1, b5283ff → 변경 후 (µs) | 29.8/41.1 → 27.7/41.4 | 27.5/35.0 → 27.4/43.8 | 27.4/30.2 → 27.7/42.2 |
| 기존 문서 Tool 동시 10, b5283ff → 변경 후 (µs) | 90.3/101.6 → 97.7/139.5 | 89.6/103.4 → 103.7/135.9 | 89.5/101.7 → 89.2/100.6 |

Spring은 루프백에서 동일 Client로 합성 시세를 순차 조회했다. 매회 10회 예열 후 100회 측정했다.
`benchmarks/quote.py`는 100회 예열 후 1,000회 순차 실행하며 호출 횟수, 가격, 상태, ID를 확인한다.
기존 경로는 두 버전에서 `benchmarks/tool_execution.py`로 측정했다. 일부 회차에서 p95가 증가해 운영 환경에서 추가 관찰이 필요하다.

## 차트 추가 전후 측정 (#35)

Darwin arm64, Python 3.13.18에서 HTTPX MockTransport로 각 100회 예열 후 1,000회 순차 호출했다.
표는 3회 반복한 p50/p95(µs)다. 현재가는 동일한 합성 replay를 사용했다. 차트는 90일 중 평일 64개 봉을 합성했고 요청당 HTTP 호출 1회와 결과 일치를 검사했다.

| 경로 | 1회 | 2회 | 3회 |
| --- | --- | --- | --- |
| get_quote 기준 9ad744b | 210.6/406.8 | 185.4/326.5 | 214.6/454.7 |
| get_quote 변경 후 | 193.5/244.2 | 192.2/232.1 | 230.1/481.0 |
| get_chart 신규 | 2311.9/4343.1 | 2021.8/3223.2 | 1425.7/2024.1 |

현재가의 별도 첫 측정에서는 p95가 변경 전 451~745µs에서 변경 후 643~1120µs로 증가했다.
동일 환경에서 두 버전을 연속 재측정한 표에서는 일관된 증가가 나타나지 않았다. 실제 네트워크와 저장소 지연은 포함하지 않으며 운영 성능 예산은 미정이다.
