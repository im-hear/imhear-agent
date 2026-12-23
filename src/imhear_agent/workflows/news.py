"""The model ranks reviewed signals. Document text, URLs and identifiers stay local."""

import json
import re

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.schemas import AgentContext, NewsAnalysis, NewsResponse
from imhear_agent.schemas.analysis import DocumentEvidence, NewsClaim
from imhear_agent.schemas.common import Contract
from imhear_agent.tools.documents import Matches

from .agent import NewsAgent
from .filing_answers import explain

# Describe mentions, not assertions about the issuer or the direction of its price.
SIGNALS = (
    ("영업이익 증가|흑자 전환|매출 증가", "긍정 요인 후보로 실적 개선"),
    ("영업이익 감소|적자 전환|매출 감소|영업손실", "위험 요인 후보로 실적 악화"),
    ("계약 해지|계약 취소|공급 중단", "위험 요인 후보로 계약 변경이나 공급 중단"),
    ("공급계약 체결|신규 수주", "긍정 요인 후보로 신규 계약"),
    ("유상증자|전환사채", "지분 희석 가능성을 살펴볼 자금 조달"),
    ("자기주식|자사주", "자사주"),
    ("배당", "배당"),
    ("태블릿|신제품|제품 출시", "제품 공개 또는 출시"),
    ("분기보고서|사업보고서|재무제표|영업실적", "정기 보고 또는 실적"),
    ("정정신고|기재정정", "공시 정정"),
    ("소송|횡령|배임", "법적 위험"),
    ("합병|분할|인수합병", "기업 구조 변경"),
)


def signals(content):
    text = "".join(content.split())
    return [
        label
        for pattern, label in SIGNALS
        if any(word.replace(" ", "") in text for word in pattern.split("|"))
    ]


class Ranking(Contract):
    indices: list[int]


def filters(query):
    q = "".join(query.split())
    articles = "뉴스" in q or "기사" in q
    filings = "공시" in q
    source = None if articles == filings else "opendart" if filings else "news"
    days = (
        1
        if "오늘" in q
        else 7
        if re.search("일주일|한주|1주|7일", q)
        else 90
        if re.search("3개월|세달|분기", q)
        else 365
        if "1년" in q
        else 30
    )
    return {"source": source, "days": days}


def cited(hit, text, ordinal):
    evidence = DocumentEvidence(
        document_id=hit.document_id,
        version=str(hit.revision),
        source=hit.source,
        url=hit.url,
        license=hit.license,
        ordinal=ordinal,
        published_at=hit.published_at,
        published_date=hit.published_date,
        collected_at=hit.collected_at,
    )
    return NewsClaim(claim=text, evidence=(evidence,))


class DocumentAgent(NewsAgent):
    async def _run(self, request: AgentContext) -> NewsResponse:
        scope = dict(
            run_id=request.run_id, context_version=request.context_version, symbol=request.symbol
        )
        args = filters(request.request.query)
        raw = await self.tools.execute(name="search_documents", arguments=args)
        hits = Matches.model_validate(raw).hits
        query = request.request.query
        for hit in hits:
            if fact := explain(hit, query):
                text, ordinal = fact
                return NewsResponse(
                    **scope,
                    status="SUCCESS",
                    result=NewsAnalysis(
                        claims=(cited(hit, text, ordinal),), risks=(), uncertainties=()
                    ),
                )
        options = []
        for hit in hits:
            labels = signals(hit.content)
            if not labels and hit.source == "opendart" and hit.ordinal and hit.opening:
                labels = signals(hit.opening)
                hit = hit.model_copy(update={"content": hit.opening, "ordinal": 0, "opening": None})
            options.extend((hit, label) for label in labels)
        if not options:
            return NewsResponse(
                **scope,
                status="INSUFFICIENT_EVIDENCE",
                message="조회한 문서에서 뒷받침할 수 있는 핵심 이슈를 찾지 못했어요.",
            )
        response = await self.llm.generate_structured(
            LLMRequest(
                messages=(
                    Message(
                        role="system",
                        content=(
                            "뉴스·공시의 핵심 이슈와 위험을 균형 있게 고르세요. "
                            "후보 번호는 0부터 시작하며 indices에 1~3개만 넣으세요. "
                            "같은 주제는 한 번만 고르세요."
                        ),
                    ),
                    Message(
                        role="user",
                        content=json.dumps([label for _, label in options], ensure_ascii=False),
                    ),
                )
            ),
            schema=Ranking,
        )
        choices = response.result.indices
        if (
            not 1 <= len(choices) <= 3
            or len(set(choices)) != len(choices)
            or any(not 0 <= i < len(options) for i in choices)
        ):
            return NewsResponse(
                **scope,
                status="INSUFFICIENT_EVIDENCE",
                message="문서와 분석 근거가 일치하지 않아요.",
            )
        claims = []
        for i in choices:
            hit, label = options[i]
            claims.append(
                cited(
                    hit, f"{hit.published_date} 자료에서 {label} 관련 언급이 있어요.", hit.ordinal
                )
            )
        return NewsResponse(
            **scope,
            status="SUCCESS",
            result=NewsAnalysis(
                claims=tuple(claims),
                risks=("언급만으로 실제 발생 여부나 주가 영향을 단정할 수 없어요.",),
                uncertainties=(f"최근 {args['days']}일간 색인된 자료만 확인했어요.",),
            ),
        )
