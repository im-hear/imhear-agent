# imhear-agent

ImHear AI 서비스의 초기 개발 환경입니다. FastAPI 시작점과 [Agent 공통 스키마 및 JSON 예시](docs/agent-schemas.md)를 포함합니다.

내부 질문 API는 먼저 국내 종목, 주문 표현, 조회 기간과 서비스 메뉴를 규칙으로 분류합니다.
홈·검색·관심종목·종목 상세·자산·주문 내역·뉴스/공시·알림·프로필·보기 설정·보안·로그인·회원가입·복구는 허용된 화면 이름을 반환합니다.
현재가·기간 분석은 등록된 읽기 도구를 호출하고, 주문 의도는 기존 주문 화면으로 인계합니다.

규칙이 의도를 확정하지 못하면 GMS로 설정된 `LLM_BASE_URL`과 `LLM_API_KEY`를 사용해 4초 한도의 구조화 분류를 한 번 요청합니다.
`INTENT_MODEL_FALLBACK=false`로 보조 분류를 끌 수 있습니다.

이전 대화가 있을 때 질문 API는 최근 메시지를 최대 8개 받습니다. 종목을 생략한 시세 질문은
앞서 사용자 발화에서 확인한 종목을 사용하고, 모의주문 수정은 명시된 조건만 주문 화면에
인계합니다. 설명을 이어갈 때는 GMS 대화 모델을 사용합니다. `CONVERSATION_LLM_MODEL`
기본값은 `LLM_MODEL`이며, `CONVERSATION_MODEL_ENABLED=false`로 모델 답변을 끌 수 있습니다.
모델은 화면이나 조회 의도 후보만 반환하며, 종목은 원문과 앱 컨텍스트에서 검증하고 주문 수량·가격은 원문에 명시된 값만 사용합니다.
모델 오류나 미설정 시 기존 질문 안내를 표시합니다. 모델에 계좌·패스키·주문 실행 도구를 전달하지 않습니다.
[시장 분석 Agent](docs/market-analysis.md)는 Spring 시세와 차트를 분석해 MarketResponse를 반환합니다.

### 모의투자 에이전트 내부 진입점

- `POST /internal/v1/questions`에 `Agent-Token` 헤더와 `{"query":"삼성전자 현재가"}`를 전달합니다. `AGENT_INTERNAL_TOKEN`이 설정된 서버에서만 사용할 수 있습니다.
- 시장 분석에는 `SPRING_MARKET_BASE_URL`과 기존 `LLM_*` 환경변수를 사용합니다. 모델 자격 증명은 서버에서 관리합니다.
- 주문 질문은 주문 입력 화면으로 안내합니다. Spring이 회원 인증과 계좌 권한 확인, 초안 생성, 패스키 승인 및 제출을 처리합니다.
- 뉴스·공시 구현은 `answer_question`의 `news_step`에 주입할 수 있습니다. 근거를 받지 못하면 Decision은 중단되고, 검증된 매매 기준이 없는 경우 보류합니다.

Spring만 내부 질문 API를 호출합니다. 요청 본문은 질문과 선택 종목을 받으며 서비스 인증에는 별도의 `Agent-Token`을 사용합니다. 거래 도구 계약과 오프라인 검증 예제는 보존되며 질문 API에서는 거래 도구를 등록하지 않습니다.

[Agent 구현 및 독립 실행 예제](docs/agent-execution.md)에서 역할별 비동기 실행 규격과 결과 병합 방법을 확인할 수 있습니다.

[LLM Client와 Mock 사용법](docs/llm-client.md)에서 모델과 API 키 없이 응답을 재현할 수 있습니다.

[Tool Harness 사용법](docs/tool-harness.md)에서 역할별 권한, 등록과 실행, 오류 처리 예제를 확인할 수 있습니다.

[Spring 현재가·차트 조회 가이드](docs/spring-quote.md)에서 MARKET 전용 `get_quote`(전일 대비 등락 포함)와 `get_chart`(일봉·주봉·월봉) 설정과 연동 테스트를 확인할 수 있습니다.

[Agent 독립 실행 가이드](docs/offline-agents.md)에서 외부 서비스 없이 Decision과 Trading 예제를 실행할 수 있습니다.

[LLM Provider 설정 및 실모델 검증](docs/llm-provider.md)에서 API 설정과 별도 실행 절차를 확인할 수 있습니다.

## 준비

- Python 3.13 (uv가 설치되지 않은 경우 `python -m pip install --user uv==0.13.10`)
- uv 0.13.10
- Docker Desktop (컨테이너 실행 시에만 필요)

`uv`가 PATH에 없으면 아래 명령의 `uv`를 `python -m uv`로 바꿉니다.
`.python-version`과 `uv.lock`을 함께 관리합니다.

## 설치와 실행

```powershell
uv sync --frozen
uv run uvicorn imhear_agent.main:app --reload --host 127.0.0.1 --port 8000
```

- 문서: http://127.0.0.1:8000/docs
- OpenAPI: http://127.0.0.1:8000/openapi.json
- 제품 경로는 아직 없으며 `/`는 404를 반환합니다.
- `.env.example`은 설정 예시입니다. uvicorn은 셸의 `UVICORN_*` 변수를 읽습니다.
  위 실행 명령의 명시적 포트/호스트가 우선하며, 로컬 `.env`를 자동으로 로드하지 않습니다.

## 검사와 패키징

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv build
```

기동 검사는 외부 연결 없이 OpenAPI가 제공되고 제품 경로가 비어 있는지 확인합니다.

## Docker

```powershell
docker compose up --build -d
docker compose down
```

호스트 포트는 8000이며 컨테이너는 일반 사용자로 실행합니다.
CI는 정적 검사·기동 검사·패키징·이미지 빌드를 수행합니다. 운영 배포는 구성하지 않습니다.

## 협업

[Discord·Mattermost 개발 알림](docs/notifications.md)에서 알림 범위·Secrets 등록·활성화 순서를 확인합니다.

- [에이전트 작업 지침](AGENTS.md)
- [공통 개발 규칙](docs/engineering/team-rules.md)
- [저장소별 개발 기준](docs/engineering/development.md)
- [Codex·팀 코드 리뷰](docs/engineering/code-review.md)
- [보안 검토 정책](SECURITY.md)

[개발 지침](AGENTS.md)을 따릅니다. 초기 설정 작업은 [#1](https://github.com/im-hear/imhear-agent/issues/1)에서 관리합니다.

[Agent 평가 기준](docs/evaluation.md)은 후속 기능 개발용 설계 자료이며 현재 구현 상태를 뜻하지 않습니다.

## 초기 설정 검증 기록

2026-12-01 로컬 검증: Ruff 정적 검사·서식, pytest 1개, wheel/sdist 패키징, Docker 이미지 빌드와 OpenAPI HTTP 200 통과.
GitHub Actions는 설정만 추가했으며 원격 실행 결과는 아직 없습니다.

## 문서 검색 (#57)

DATA rag_search와 동일한 BGE-M3 digest 및 1024차원 벡터를 사용한다.
.env에 DOCUMENT_PG_HOST, DOCUMENT_PG_PORT, DOCUMENT_PG_DATABASE, DOCUMENT_PG_PASSWORD
(document_reader 전용), DOCUMENT_PG_SSLMODE, RAG_OLLAMA_PORT를 설정한다.
원격 DB는 verify-full 또는 사설 터널을 사용한다. 모델 서버는 loopback에 둔다.
KST 게시일과 수집·준비·색인 시각을 제한하고 문서마다 가장 가까운 청크 하나만 반환한다.

## 뉴스·공시 질문 (#58–60)

내부 질문 API에서 NEWS는 문서만, ANALYSIS와 DECISION은 시세와 문서를 조회한다.
종목 및 기준 시각은 서버에서 고정한다. 기본 기간은 최근 30일이고 최대 5건을 조회한다.
문서에서 로컬 규칙으로 찾은 주제 후보만 모델이 선별한다. 본문·링크·질문은 뉴스 모델에
전달하지 않는다. 결과는 원문 사실을 확정하는 요약이 아니라 관련 언급과 검토할 요인이다.
조회 결과가 없거나 후보를 확인할 수 없으면 판단을 보류한다. 출처 정보에는 문서 ID,
버전, 청크 순번, 라이선스, 원문 링크, 수집 시각과 게시일이 포함된다.

### 뉴스 종목 범위 (#70)

뉴스·공시 단독 질문은 DATA config/news-kospi-targets.json을 복사한
src/imhear_agent/workflows/news_symbols.json 중 숫자 6자리 종목만 사용한다.
마스터 갱신 시 동일 파일을 다시 복사하고 tests/test_news_symbols.py를 실행한다.
선택 종목과 언급 종목이 다르면 재질문한다. 이 뉴스 허용 목록은 주문 허용 목록과 별개이며,
시장 분석 추가 종목은 docs/market-analysis.md의 지원 목록에서 따로 관리한다.
뉴스는 Wikinews와 정책브리핑, 공시는 OpenDART만 조회한다.

### 뉴스·공시 회귀 평가 (#71)

- `uv run python -m benchmarks.rag`는 고정 문서와 모의 순위 모델로 6개 질문을 재생한다.
  실제 벡터 순위와 모델 품질은 측정하지 않는다. pytest에서도 실행한다.
- `uv run python -m benchmarks.rag --live`는 읽기 계정, 로컬 BGE-M3, LLM 환경이 필요하다.
  2026-12-21 공시 2건을 현재 시점의 최근 30일 범위에서 조회한다. 기간 만료 시
  CASES의 기준 ID와 기대 표현을 검토해 교체한다. 실제 모델 호출 비용이 발생한다.
- hitAt4는 정답 문서가 상위 네 건에 포함된 비율, sourceMatch는 정답이 있는 질문 중
  답변의 기대 표현과 원문 문단·출처·버전이 모두 일치한 비율이다.
  abstention은 근거 부족과 조회 결과 없음의 상태 일치율이며 해당 질문이 없으면 null이다.
  p95Ms는 질문별 소요 시간의 95백분위다. 한 건이라도 실패하면 종료 코드 1을 반환한다.
- 로컬 모델 예열 후 실공시 2건을 같은 질의로 검증했다. 첫 문단 보완 전후 hitAt4는
  2/2, sourceMatch는 1/2에서 2/2로 변경됐다. p95Ms는 6485에서 4615로 관측됐다.
  두 건의 기능 검증으로 일반적인 응답 시간이나 정확도를 추정할 수 없다.
