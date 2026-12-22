import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from imhear_agent.clients.llm import LLMError, LLMErrorCode
from imhear_agent.main import app
from imhear_agent.workflows import conversation, semantic_intent
from imhear_agent.workflows.intake import ConversationTurn, Question, classify
from imhear_agent.workflows.semantic_intent import Candidate, accept_candidate, route_question


@pytest.mark.parametrize(
    ("query", "destination"),
    [
        ("홈 화면 보여 줘", "HOME"),
        ("종목 검색 열어줘", "SEARCH"),
        ("관심종목 보여 줘", "WATCHLIST"),
        ("삼전 종목 상세", "STOCK"),
        ("내 자산 열어 줘", "ASSETS"),
        ("모의 주문 체결 내역", "ORDERS"),
        ("삼성전자 뉴스 화면", "NEWS"),
        ("삼성전자 공시 목록", "DISCLOSURES"),
        ("목표가 알림", "NOTIFICATIONS"),
        ("내 관심종목 알림 화면 열어줘", "NOTIFICATIONS"),
        ("모의계좌 주문 내역 보여줘", "ORDERS"),
        ("내 프로필", "PROFILE"),
        ("글자 크기 바꾸고 싶어", "SETTINGS"),
        ("패스키 등록하고 싶어", "SECURITY"),
        ("로그인 화면으로", "LOGIN"),
        ("회원 가입 화면", "SIGNUP"),
        ("비밀번호를 잊었어", "RECOVER"),
    ],
)
def test_rules_cover_supported_destinations(query, destination):
    assert classify(Question(query=query)).destination == destination


def test_explicit_order_wins_over_account_word():
    route = classify(Question(query="모의계좌에서 삼성전자 시장가 2주 매수해 주세요"))
    assert route.intent == "ORDER_DRAFT"
    assert route.destination is None


def test_service_overview_without_model(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    route = asyncio.run(route_question(Question(query="아임히어에서 뭐 할 수 있어?")))
    assert route.intent == "GUIDE"
    assert route.message and "모의계좌" in route.message


def test_service_guide_returns_reviewed_content_without_order_route():
    question = Question(query="모의주문에서 언제 실제로 보내나요?")
    route = accept_candidate(
        question,
        Candidate(action="GUIDE", destination=None, guide_topic="ORDERS"),
        classify(question),
    )
    assert route.intent == "GUIDE"
    assert route.message and "패스키" in route.message and "미확정" in route.message


@pytest.mark.parametrize(
    ("query", "answer_word"),
    [
        ("주식에 대해 알려줘", "지분"),
        ("시장가·지정가", "체결 가격"),
        ("배당이 뭐야", "주주"),
        ("ETF가 뭐야", "거래소"),
        ("차트 듣기", "소리"),
        ("모의주문 하는 법", "패스키"),
    ],
)
def test_educational_questions_answer_without_symbol_or_model(monkeypatch, query, answer_word):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    route = asyncio.run(route_question(Question(query=query)))
    assert route.intent == "GUIDE"
    assert route.symbol is None and route.destination is None
    assert route.message and answer_word in route.message


def test_quote_without_symbol_only_asks_for_missing_field(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    route = asyncio.run(route_question(Question(query="현재가 알려줘")))
    assert route.intent is None
    assert route.message and "종목 이름" in route.message


def test_navigation_http_contract_without_model_or_market(monkeypatch):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-navigation-token")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/questions",
            headers={"agent-token": "test-navigation-token"},
            json={"query": "주문 체결 내역 보여줘"},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["route"]["intent"] == "NAVIGATE"
    assert result["route"]["destination"] == "ORDERS"
    assert result["route"]["symbol"] is None
    assert result["runId"] is None


@pytest.mark.parametrize(
    ("query", "destination", "action", "expected"),
    [
        ("지금 내가 들고 있는 거 어디에서 봐?", "ASSETS", "NAVIGATE", "NAVIGATE"),
        ("삼전 모의로 두 주 담고 싶어", None, "ORDER_FORM", "ORDER_DRAFT"),
        ("삼전 모의 매수 말고 가격만", None, "ORDER_FORM", None),
        ("삼전 뉴스도 보고 2주 매수", None, "ORDER_FORM", "NEWS"),
        ("삼전 2주 매수 조건이면 어떨까", None, "ORDER_FORM", None),
        ("삼전이나 네이버를 2주 사고 싶어", None, "ORDER_FORM", None),
        ("삼성전자우 현재는?", None, "QUOTE", None),
        ("삼전 지난해 말 차트", None, "TREND", None),
        ("삼전 지난해 말 차트", None, "QUOTE", None),
    ],
)
def test_model_cannot_choose_unverified_order_or_symbol(query, destination, action, expected):
    q = Question(query=query)
    candidate = Candidate(action=action, destination=destination)
    assert accept_candidate(q, candidate, classify(q)).intent == expected


def test_gms_only_for_unresolved_and_uses_no_tools(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://gms.ssafy.io/gmsapi/api.openai.com/v1")
    monkeypatch.setenv("INTENT_MODEL_FALLBACK", "true")
    monkeypatch.setenv("INTENT_LLM_MODEL", "gpt-6-luna")
    calls = []

    class Client:
        def __init__(self, settings):
            assert settings.timeout_seconds == 4
            assert settings.model == "gpt-6-luna"
            assert settings.temperature is None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def generate_structured(self, request, *, schema):
            assert not request.tools
            assert "주식시장 분석" in request.messages[0].content
            assert "ImHear 사용 안내" in request.messages[0].content
            calls.append(request)
            if len(calls) == 2:
                raise LLMError(LLMErrorCode.TIMEOUT)
            return SimpleNamespace(result=schema(action="NAVIGATE", destination="ASSETS"))

    monkeypatch.setattr(semantic_intent, "ChatCompletionsClient", Client)
    assert asyncio.run(route_question(Question(query="삼성전자 현재가"))).mode == "QUOTE"
    assert asyncio.run(route_question(Question(query="내 자산 열어 줘"))).destination == "ASSETS"
    assert not calls
    route = asyncio.run(route_question(Question(query="내가 들고 있는 거 어디에서 봐?")))
    assert route.destination == "ASSETS"
    assert asyncio.run(route_question(Question(query="어디에서 볼 수 있지"))).intent is None
    assert len(calls) == 2


def test_gms_explains_follow_up_using_both_previous_turns(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://gms.ssafy.io/gmsapi/api.openai.com/v1")
    monkeypatch.setenv("CONVERSATION_MODEL_ENABLED", "true")
    monkeypatch.setenv("INTENT_MODEL_FALLBACK", "true")

    class Client:
        def __init__(self, settings):
            assert settings.timeout_seconds == 8

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def generate_structured(self, request, *, schema):
            assert not request.tools
            payload = json.loads(request.messages[-1].content)
            assert payload == {
                "question": "쉬운 예를 들어줘",
                "history": [
                    {"role": "user", "content": "ETF가 뭐야?"},
                    {"role": "assistant", "content": "ETF는 여러 종목을 담을 수 있는 펀드예요."},
                ],
            }
            return SimpleNamespace(result=schema(answer="여러 기업을 담은 바구니로 생각해 보세요."))

    monkeypatch.setattr(conversation, "ChatCompletionsClient", Client)
    response = asyncio.run(
        route_question(
            Question(
                query="쉬운 예를 들어줘",
                history=(
                    ConversationTurn(role="user", content="ETF가 뭐야?"),
                    ConversationTurn(
                        role="assistant", content="ETF는 여러 종목을 담을 수 있는 펀드예요."
                    ),
                    ConversationTurn(role="user", content="계좌번호는 테스트 값"),
                ),
            )
        )
    )
    assert response.intent == "GUIDE" and "바구니" in response.message


@pytest.mark.parametrize(
    ("query", "history", "intent", "symbol", "message"),
    [
        ("그럼 지금 얼마야?", ["삼성전자 종목 상세"], "MARKET", "005930", None),
        ("삼성전자", ["현재가 알려줘"], "MARKET", "005930", None),
        ("현재가는?", ["삼성전자 설명", "삼성전자우"], None, None, "종목 이름"),
        ("삼성전자 모의 매수하고 싶어", [], "ORDER_DRAFT", "005930", "몇 주"),
        ("두 주", ["삼성전자 모의 매수하고 싶어"], "ORDER_DRAFT", "005930", "어떤 방식"),
        (
            "그럼 시장가로",
            ["삼성전자 모의 매수하고 싶어", "두 주", "시장가랑 지정가는 뭐가 달라?"],
            "ORDER_DRAFT",
            "005930",
            "패스키",
        ),
        ("3주로 바꿔줘", ["삼성전자 시장가 2주 매수"], "ORDER_DRAFT", "005930", "패스키"),
        ("2주로", ["삼성전자 시장가 1주 매수", "취소해줘"], None, None, "어떤 부분"),
        ("2주로", ["삼성전자 시장가 1주 매수", "네이버 현재가"], None, None, "어떤 부분"),
    ],
)
def test_contextual_routes(monkeypatch, query, history, intent, symbol, message):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    q = Question(
        query=query, history=tuple(ConversationTurn(role="user", content=text) for text in history)
    )
    route = asyncio.run(route_question(q))
    assert route.intent == intent
    assert route.symbol == symbol
    if message:
        assert message in route.message
