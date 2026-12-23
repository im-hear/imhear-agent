"""Conservative routing of explicit Korean requests for one supported symbol."""

import re
import unicodedata
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field

from imhear_agent.schemas import AgentContext
from imhear_agent.schemas.common import AgentRequest, Contract, Symbol

from .market.evidence import Horizon
from .news_symbols import news_symbol

Intent = Literal[
    "MARKET", "NEWS", "ANALYSIS", "DECISION", "ORDER_DRAFT", "ANALYZED_DRAFT", "NAVIGATE", "GUIDE"
]
Destination = Literal[
    "HOME",
    "SEARCH",
    "WATCHLIST",
    "STOCK",
    "ASSETS",
    "ORDERS",
    "NEWS",
    "DISCLOSURES",
    "NOTIFICATIONS",
    "PROFILE",
    "SETTINGS",
    "SECURITY",
    "LOGIN",
    "SIGNUP",
    "RECOVER",
]
ALIASES = {
    "005930": ("삼성전자", "삼전"),
    "000660": ("sk하이닉스", "하이닉스"),
    "035420": ("네이버", "naver"),
    "005380": ("현대차", "현대자동차"),
    "035720": ("카카오",),
    "373220": ("lg에너지솔루션", "엘지에너지솔루션", "lg엔솔"),
}
MARKET_ONLY_ALIASES = {"086280": ("현대글로비스",)}
MARKET_ALIASES = {**ALIASES, **MARKET_ONLY_ALIASES}


class ConversationTurn(Contract):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=500, repr=False)


class Question(Contract):
    query: str = Field(min_length=1, max_length=500, repr=False)
    symbol: Symbol | None = None
    history: tuple[ConversationTurn, ...] | None = Field(default=None, max_length=8, repr=False)


class Route(Contract):
    intent: Intent | None = None
    symbol: Symbol | None = None
    message: str | None = None
    horizon: Horizon | None = None
    mode: Literal["QUOTE", "TREND"] | None = None
    destination: Destination | None = None


def compact_query(question: Question) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", question.query).casefold())


_UNSUPPORTED_SYMBOL = re.compile("삼성전자우|카카오뱅크|카카오페이|카카오게임즈|현대차우")
_ORDER_BLOCK = re.compile(
    "아니|않|말고|금지|취소|말아|대신|빼고|하지마|방법|뜻|의미|내역|했어|"
    "추천|가능여부|비교|조건이면|예시|가정|라고|인용|설명"
)
_NAVIGATION: tuple[tuple[Destination, str], ...] = (
    ("ORDERS", r"주문.?체결|체결내역|주문내역|제출기록|미체결|체결됐"),
    ("SECURITY", r"계정보안|보안설정|패스키등록|패스키관리|복구코드|간편인증설정"),
    ("RECOVER", r"비밀번호(?:를)?(찾|잊|재설정)|계정복구|패스키복구"),
    (
        "NOTIFICATIONS",
        r"알림함|알림목록|알림설정|알림화면|알림보여|웹푸시|푸시설정|목표가알림|안읽은알림|관심종목알림",
    ),
    ("ASSETS", r"내자산|보유종목|보유주식|모의계좌|예수금|내잔고|계좌잔고|평가금액"),
    ("WATCHLIST", r"관심종목|즐겨찾기|찜한종목"),
    ("SETTINGS", r"보기설정|글자크기|큰글씨|고대비|색상테마|음성모드|화면읽기설정|앱설치|pwa"),
    ("PROFILE", r"내프로필|마이페이지|회원정보|내정보"),
    ("SIGNUP", r"회원가입|가입화면|가입페이지"),
    ("LOGIN", r"로그인"),
    ("SEARCH", r"종목검색|기업검색|종목찾"),
    ("STOCK", r"종목상세|상세화면|상세페이지"),
    ("DISCLOSURES", r"공시(?:목록|화면|탭|페이지)"),
    ("NEWS", r"뉴스(?:목록|화면|탭|페이지)|기사목록"),
    ("HOME", r"홈화면|첫화면|메인화면|홈으로|시장요약|시장지표|종목순위"),
)


def navigation_route(question: Question, destination: Destination) -> Route | None:
    symbol = resolve_symbol(question) if destination in {"STOCK", "NEWS", "DISCLOSURES"} else None
    if destination == "STOCK" and not symbol:
        return None
    return Route(
        intent="NAVIGATE",
        symbol=symbol,
        destination=destination,
        message="관련 화면을 열 수 있어요.",
    )


def _resolve_symbol(question: Question, aliases: dict[str, tuple[str, ...]]) -> Symbol | None:
    query = unicodedata.normalize("NFKC", question.query).casefold()
    compact = compact_query(question)
    if _UNSUPPORTED_SYMBOL.search(compact):
        return None
    symbols = set(re.findall(r"(?<![\d,])[0-9]{6}(?![\d,]|\s*(?:원|주))", query))
    for symbol, names in aliases.items():
        if any(alias in compact for alias in names):
            symbols.add(symbol)
    if question.symbol:
        symbols.add(question.symbol)
    return next(iter(symbols)) if len(symbols) == 1 and symbols.issubset(aliases) else None


def resolve_symbol(question: Question) -> Symbol | None:
    return _resolve_symbol(question, ALIASES)


def resolve_market_symbol(question: Question) -> Symbol | None:
    return _resolve_symbol(question, MARKET_ALIASES)


def build_context(question: Question, route: Route) -> AgentContext:
    if not route.symbol or not route.intent:
        raise ValueError("Unresolved question")
    return AgentContext(
        run_id=str(uuid4()),
        context_version="1",
        symbol=route.symbol,
        request=AgentRequest(query=question.query),
        intent=route.intent,
        cutoff_at=datetime.now(UTC),
    )


_PERIOD = re.compile(r"(?:[0-9]+|한|두|세|일|삼|육|십이)(?:개월|달|년|주간?|일)|분기")
_HORIZONS = {
    Horizon.RECENT: ("한달", "1달", "1개월", "일개월", "30일"),
    Horizon.QUARTER: ("세달", "3달", "3개월", "삼개월", "13주", "13주간", "분기"),
    Horizon.YEAR: ("1년", "일년", "한해", "12개월", "십이개월"),
}


def market_route(text: str, symbol: str, market: bool) -> Route:
    periods = _PERIOD.findall(text.replace(symbol, "").replace("한해", "1년"))
    horizons = {
        next((h for h, names in _HORIZONS.items() if period in names), None) for period in periods
    }
    if (
        None in horizons
        or len(horizons) > 1
        or re.search("지난달|작년|지난해|지난분기|이번달|올해|어제", text)
    ):
        return Route(symbol=symbol, message="최근 한 달, 3개월, 1년 중 한 기간을 선택해 주세요.")
    if horizons or re.search("분석|차트|흐름|추세|거래량|고점|저점|고가|저가|수익률|변화", text):
        return Route(
            intent="MARKET",
            symbol=symbol,
            mode="TREND",
            horizon=next(iter(horizons), Horizon.RECENT),
        )
    if market or re.search("얼마|가격", text):
        return Route(intent="MARKET", symbol=symbol, mode="QUOTE")
    return Route(symbol=symbol, message="현재가 또는 기간별 주가 흐름 중 무엇이 궁금하신가요?")


def classify(question: Question) -> Route:
    compact = compact_query(question)
    symbol = resolve_symbol(question)
    navigation = None
    if not re.search("아니|않|말고|금지|취소|말아|대신|빼고|하지마", compact):
        destinations = [target for target, pattern in _NAVIGATION if re.search(pattern, compact)]
        if "NOTIFICATIONS" in destinations and "관심종목알림" in compact:
            destinations = [target for target in destinations if target != "WATCHLIST"]
        if "ORDERS" in destinations and "모의계좌주문내역" in compact:
            destinations = [target for target in destinations if target != "ASSETS"]
        if len(destinations) == 1:
            navigation = navigation_route(question, destinations[0])
    news = any(word in compact for word in ("뉴스", "기사", "공시"))
    if news and not navigation:
        target = news_symbol(question.query, question.symbol)
        if not target:
            return Route(message="뉴스·공시를 조회할 종목을 한 개 지정해 주세요.")
        if not re.search(
            "매수|매도|구매|주문|초안|판단|살까|팔까|현재가|주가|차트|시세|등락", compact
        ):
            return Route(intent="NEWS", symbol=target)
        if target != symbol:
            return Route(message="이 종목은 뉴스·공시만 조회할 수 있어요.")
    if not symbol:
        if navigation:
            return navigation
        market_symbol = resolve_market_symbol(question)
        if (
            market_symbol
            and not news
            and not re.search("판단|살까|팔까|매수|매도|구매|주문|초안|추천", compact)
        ):
            market = any(word in compact for word in ("현재가", "주가", "차트", "시세", "등락"))
            return market_route(compact, market_symbol, market)
        return Route(message="지원하는 국내 종목을 한 개 지정해 주세요.")
    market = any(word in compact for word in ("현재가", "주가", "차트", "시세", "등락"))
    decision = any(word in compact for word in ("판단", "살까", "팔까", "매수할까", "매도할까"))
    buy, sell = "매수" in compact or "구매" in compact, "매도" in compact
    direct_request = re.search(
        r"(?:매수|매도|구매)(?:해줘|해주세요|하고싶어(?:요)?|할게요?)?[.!。！]?$",
        compact,
    )
    order_context = (
        ("시장가" in compact) != ("지정가" in compact)
        or "모의" in compact
        or re.search(r"[0-9]+주", compact) is not None
    )
    ambiguous = _ORDER_BLOCK.search(compact)
    mixed_price_type = "시장가" in compact and "지정가" in compact
    if (
        buy != sell
        and not ambiguous
        and not mixed_price_type
        and (
            "초안" in compact
            or (direct_request and order_context and not (news or market or decision))
        )
    ):
        # Only classify. The authenticated order form owns confirmation and writes.
        return Route(intent="ANALYZED_DRAFT" if decision else "ORDER_DRAFT", symbol=symbol)
    if navigation and not (market or decision):
        return navigation
    if decision:
        return Route(intent="DECISION", symbol=symbol)
    if news:
        return Route(intent="ANALYSIS" if market else "NEWS", symbol=symbol)
    if re.search("매수|매도|주문|추천|사줘|팔아|예측|전망|날씨", compact):
        return Route(symbol=symbol, message="현재가와 과거 시세 분석만 지원해요.")
    return market_route(compact, symbol, market)
