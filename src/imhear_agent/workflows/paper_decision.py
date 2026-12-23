"""Evidence-backed decision for the paper-trading workflow."""

from imhear_agent.schemas import DecisionRequest, DecisionResponse
from imhear_agent.schemas.trading import Decision
from imhear_agent.workflows.agent import DecisionAgent


class PaperDecisionAgent(DecisionAgent):
    async def _run(self, request: DecisionRequest) -> DecisionResponse:
        context = request.context
        market = request.market.result
        news = request.news.result
        market_refs = tuple(fact.source_ref for fact in market.facts) if market else ()
        news_refs = (
            tuple(
                f"{item.document_id}@{item.version}"
                for claim in news.claims
                for item in claim.evidence
            )
            if news
            else ()
        )
        if not market_refs or not news_refs:
            return DecisionResponse(
                run_id=context.run_id,
                context_version=context.context_version,
                symbol=context.symbol,
                status="INSUFFICIENT_EVIDENCE",
                message="시세와 뉴스·공시 양쪽의 근거를 확인해 주세요.",
            )
        return DecisionResponse(
            run_id=context.run_id,
            context_version=context.context_version,
            symbol=context.symbol,
            status="SUCCESS",
            result=Decision(
                decision="HOLD",
                reason_summary=(
                    "시세와 뉴스·공시 근거를 확인했어요. 검증된 매매 기준이 없어 판단을 보류해요."
                ),
                risks=("시세와 공개 자료는 이후 달라질 수 있어요.",),
                evidence_refs=tuple(dict.fromkeys((*market_refs, *news_refs))),
            ),
        )
