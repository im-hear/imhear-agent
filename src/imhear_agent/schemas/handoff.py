"""Pure eligibility checks for one step. No routing, model calls or order inference."""

from .common import AgentError, AgentResponse
from .trading import Decision, DecisionRequest, DecisionResponse, TradingRequest, TradingResponse


def _stop(request, status, code, message):
    ctx = request.context
    response = DecisionResponse if isinstance(request, DecisionRequest) else TradingResponse
    error = None
    if status in {"BLOCKED", "FAILED"}:
        error = AgentError(code=code, detail=message, retryable=False)
    return response(
        run_id=ctx.run_id,
        context_version=ctx.context_version,
        symbol=ctx.symbol,
        status=status,
        error=error,
        message=None if error else message,
    )


def _upstream_stop(request, *responses: AgentResponse):
    # A missing field cannot hide an access denial or a failed analysis.
    for status in (
        "STOPPED",
        "BLOCKED",
        "FAILED",
        "NEEDS_INPUT",
        "NO_DATA",
        "INSUFFICIENT_EVIDENCE",
        "PARTIAL",
    ):
        if any(r.status == status for r in responses):
            return _stop(
                request,
                "INSUFFICIENT_EVIDENCE" if status == "PARTIAL" else status,
                "UPSTREAM_" + status,
                "선행 단계의 결과를 확인해주세요.",
            )
    return None


def decision_stop(request: DecisionRequest) -> DecisionResponse | None:
    if request.context.intent not in {"DECISION", "ANALYZED_DRAFT"}:
        return _stop(request, "BLOCKED", "DECISION_NOT_REQUESTED", "판단 요청이 없습니다.")
    if stop := _upstream_stop(request, request.market, request.news):
        return stop
    quote = request.context.quote
    if not quote or quote.status != "fresh":
        return _stop(request, "INSUFFICIENT_EVIDENCE", None, "최신 시세를 확인할 수 없습니다.")
    return None


def check_evidence(request: DecisionRequest, result: Decision) -> None:
    market, news = request.market.result, request.news.result
    if not market or not news:
        raise ValueError("Missing analysis")
    refs = {fact.source_ref for fact in market.facts}
    refs.update(f"{e.document_id}@{e.version}" for c in news.claims for e in c.evidence)
    if not refs.issuperset(result.evidence_refs):
        raise ValueError("Unknown evidence reference")


def trading_stop(request: TradingRequest) -> TradingResponse | None:
    intent = request.context.intent
    analyses, decision = request.analyses, request.decision
    if intent == "ANALYZED_DRAFT":
        if not analyses or not decision:
            return _stop(
                request, "BLOCKED", "MISSING_HANDOFF", "같은 실행의 분석과 판단이 필요합니다."
            )
        if stop := _upstream_stop(request, analyses.market, analyses.news, decision):
            return stop
        if decision.cutoff_at is None:
            return _stop(request, "BLOCKED", "MISSING_HANDOFF", "판단 기준 시각이 없습니다.")
        try:
            check_evidence(analyses, decision.result)
        except ValueError:
            return _stop(request, "BLOCKED", "UNKNOWN_EVIDENCE", "판단 근거를 확인할 수 없습니다.")
        direction = decision.result.decision
        if direction == "HOLD" or (request.side and direction != request.side):
            return _stop(
                request, "BLOCKED", "DECISION_CONFLICT", "판단과 주문 방향을 확인해주세요."
            )
    elif intent != "ORDER_DRAFT" or analyses or decision:
        return _stop(request, "BLOCKED", "DRAFT_NOT_REQUESTED", "주문 초안 요청을 확인해주세요.")
    quote = request.context.quote
    if (intent == "ANALYZED_DRAFT" and not quote) or (quote and quote.status != "fresh"):
        return _stop(request, "INSUFFICIENT_EVIDENCE", None, "최신 시세를 확인할 수 없습니다.")
    if prompt := request.input_prompt():
        return _stop(request, "NEEDS_INPUT", None, prompt)
    return None
