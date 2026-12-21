# Agent 구조·실행 기준

기준일: 2026-12-08. 현재 FastAPI bootstrap 상태와 아래 목표를 구분한다. LangGraph·영속 checkpointer·모델 client의 설치/구현 여부는 pyproject.toml과 코드를 확인한다.

## 기본 배치

```text
src/imhear_agent/
  main.py                 # 앱 생성·lifespan·router 연결
  api/                    # routers·HTTP schema·인증 dependency
  workflows/
    market/               # 금융/뉴스 분석 상태·노드·조합
    trading/              # 주문 의도·초안 인계
    routing/              # 의도 분류
  tools/                  # allowlist·검증된 호출 계약
  rag/                    # 검색·근거·인용 검증
  clients/                # Spring·검색·모델 외부 I/O
  persistence/            # 대화·checkpoint 저장 어댑터(도입 시)
  core/                   # 설정·공통 오류·관측
tests/                    # 단위·계약·통합·평가
```

- HTTP → application/workflow → tool/client/repository 방향으로 협력한다. route에서 프롬프트·검색·전체 그래프를 작성하지 않는다. 폴더는 필요할 때 만들고 단순 요청에 LangGraph를 강제하지 않는다.
- 노드는 명시적 입력/상태/결과를 가진 작은 단계로 만든다. 사용자·run·종목·기준 시각·문서 범위를 구조화하고 state 전체를 임의 dict로 덮어쓰지 않는다.
- 동일 요청 context를 시장/뉴스 분석에 전달하고 결과를 검증한 뒤 판단·초안으로 인계한다. Tool과 Agent 역할을 구분하며 임의의 다중 Agent를 추가하지 않는다.
- 모델 출력은 Pydantic 등으로 파싱·검증하고 허용된 전이만 적용한다. prompt 문구가 서버 인가나 주문 승인 경계를 대신하지 않는다.
- HTTP client/pool/checkpointer는 lifespan/dependency로 주입하고 종료한다. 직접 호출하는 동기 DB/SDK utility는 자동 offload되지 않으므로 async client 또는 명시적 동기 경계를 사용한다.
- 프롬프트·모델·Tool schema·평가셋·검색 설정 버전을 함께 추적한다. 배포 가능한 코드와 실험 notebook/임시 스크립트를 분리한다.

## 재개·외부 효과·품질

- LangGraph 도입 시 checkpointer의 run/thread 소유권을 서버에서 검증한다. thread ID만 안다는 이유로 타 사용자 상태를 읽거나 재개할 수 없게 한다.
- checkpoint 저장과 외부 Tool 성공은 같은 트랜잭션이 아니다. 초안 생성 등 외부 상태 변경에는 영속 작업 ID/멱등 키와 결과 확인을 사용한다.
- 재시도/재개가 승인·주문 전송을 수행하지 않도록 Spring 권한으로 차단한다. 응답 유실은 결과 미확인으로 다루고 중복 초안을 생성하지 않는다.
- timeout·취소·예산·재시도는 [예외처리 기준](error-handling.md)을 따른다. 스트림 출력은 생성 중과 검증 완료를 구분한다.
- 고정 모델/Tool 응답 단위 테스트, Spring/검색 응답 계약 테스트, 실제 모델 평가를 분리한다. 정확성·근거·금융 수치·금지 실행과 함께 지연·토큰·비용을 [성능 기준](performance.md)으로 비교한다.

## 도입 도구와 강제 수단

- FastAPI APIRouter·Pydantic·HTTPX는 HTTP 계약과 경계 검증, Ruff·pytest는 정적/동작 검증에 사용한다. 실제 의존성은 lockfile을 확인한다.
- LangGraph는 병렬 분석·상태 전이·취소/재개가 필요한 workflow에서 도입한다. 평가셋·버전 관리·timeout/비용 한도를 함께 구현한다.
- 추적은 기존 구조화 로그/traceId를 먼저 사용하고 서비스 간 추적이 필요해지면 OpenTelemetry 등과 연결한다. 외부 평가/추적 SaaS에 원문 대화·계좌를 자동 업로드하지 않는다.

## 공식 참고

[FastAPI 여러 파일](https://fastapi.tiangolo.com/tutorial/bigger-applications/),
[lifespan](https://fastapi.tiangolo.com/advanced/events/),
[async](https://fastapi.tiangolo.com/async/),
[LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence).
폴더와 모듈 구성은 ImHear의 선택이다.
