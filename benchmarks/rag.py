"""Offline regression and optional live retrieval, using the real news tool and agent."""

import argparse
import asyncio
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import perf_counter
from types import SimpleNamespace

from imhear_agent.clients.documents import Hit, search, sources_for
from imhear_agent.schemas.common import KST
from imhear_agent.tools.documents import news_executor
from imhear_agent.workflows.intake import Question, build_context, classify
from imhear_agent.workflows.news import DocumentAgent, Ranking


@dataclass(frozen=True)
class Case:
    key: str
    query: str
    symbol: str
    status: str
    expected: str | None = None
    phrase: str = ""


DIVIDEND = "dart:20261221800276"
SHARES = "dart:20261221000336"
CASES = (
    Case("dividend", "현대글로비스 배당 공시", "086280", "SUCCESS", DIVIDEND, "배당"),
    Case("shares", "SK하이닉스 공시", "000660", "SUCCESS", SHARES, "자사주"),
    Case("launch", "삼성전자 일주일 뉴스", "005930", "SUCCESS", "policy:148000111:005930", "출시"),
    Case("today", "삼성전자 오늘 뉴스", "005930", "NO_DATA"),
    Case("source", "현대글로비스 뉴스", "086280", "NO_DATA"),
    Case("no_signal", "카카오 공시", "035720", "INSUFFICIENT_EVIDENCE"),
)
CUTOFF = datetime(2026, 12, 23, 3, tzinfo=UTC)


def corpus():
    # Synthetic text; the first two identifiers also serve as live retrieval labels.
    for key, symbol, age, content in [
        (DIVIDEND, "086280", 2, "배당 기준일 변경"),
        (SHARES, "000660", 2, "자기주식 취득 결과"),
        ("policy:148000111:005930", "005930", 4, "신제품 출시"),
        ("dart:20261222000001", "005930", 1, "영업손실"),
        ("dart:20261222000002", "035720", 1, "기타사항"),
    ]:
        policy = key.startswith("policy:")
        published = CUTOFF - timedelta(days=age)
        yield Hit(
            document_id=key,
            symbol=symbol,
            revision=1,
            ordinal=0,
            source="policy" if policy else "opendart",
            license="KOGL-1 (대한민국 정책브리핑)" if policy else "OpenDART",
            url=(
                "https://www.korea.kr/news/policyNewsView.do?newsId="
                if policy
                else "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
            )
            + key.split(":")[1],
            published_date=published.astimezone(KST).date(),
            published_at=published,
            collected_at=published,
            content=content,
        )


async def replay(request):
    end = request.cutoff.astimezone(KST).date()
    return [
        h
        for h in corpus()
        if h.symbol == request.symbol
        and h.source in sources_for(request.source)
        and 0 <= (end - h.published_date).days < request.days
    ][: request.limit]


class FirstSignal:
    async def generate_structured(self, request, *, schema):
        return SimpleNamespace(result=Ranking(indices=[0]))


def proof_text(hit, ordinal):
    if ordinal == hit.total_ordinal and hit.total_text:
        return (hit.opening or hit.content) + " " + hit.total_text
    return hit.content if ordinal == hit.ordinal else hit.opening


def supported(claim, hits, case):
    return case.phrase in claim.claim and all(
        any(
            e.document_id == h.document_id == case.expected
            and e.version == str(h.revision)
            and e.url == h.url
            and e.source == h.source
            and (
                e.ordinal == h.ordinal
                or (e.ordinal == 0 and h.opening)
                or (e.ordinal == h.total_ordinal and h.total_text and h.source == "opendart")
            )
            and any(
                word in "".join(proof_text(h, e.ordinal).split())
                for word in (("자기주식", "자사주") if case.phrase == "자사주" else (case.phrase,))
            )
            and e.published_at == h.published_at
            and e.collected_at == h.collected_at
            and e.published_date == h.published_date
            and e.license == h.license
            and h.symbol == case.symbol
            for h in hits
        )
        for e in claim.evidence
    )


async def measure(case, lookup, cutoff, model):
    hits = []
    lookup_error = None

    async def record(request):
        nonlocal lookup_error
        try:
            hits.extend(await lookup(request))
        except Exception as exc:
            lookup_error = type(exc).__name__
            raise
        return hits

    start = perf_counter()
    question = Question(query=case.query)
    route = classify(question)
    status = "ROUTE_ERROR"
    grounded = False
    if route.intent == "NEWS" and route.symbol == case.symbol:
        ctx = build_context(question, route).model_copy(update={"cutoff_at": cutoff})
        response = await DocumentAgent(llm=model, tools=news_executor(ctx, record)).run(ctx)
        status = response.status
        if status == "SUCCESS" and response.result:
            claims = response.result.claims
            grounded = bool(claims) and all(supported(c, hits, case) for c in claims)
    ids = [h.document_id for h in hits[:4]]
    rank = ids.index(case.expected) + 1 if case.expected in ids else None
    passed = status == case.status and (not case.expected or bool(rank and grounded))
    return dict(
        case=case.key,
        status=status,
        lookupError=lookup_error,
        rank=rank,
        grounded=grounded,
        passed=passed,
        elapsedMs=round(1000 * (perf_counter() - start), 3),
    )


async def evaluate(cases=CASES, lookup=replay, cutoff=CUTOFF, model=None):
    rows = [await measure(c, lookup, cutoff, model or FirstSignal()) for c in cases]
    positive = [r for c, r in zip(cases, rows, strict=True) if c.expected]
    negative = [r for c, r in zip(cases, rows, strict=True) if not c.expected]

    def rate(group, key):
        return sum(bool(r[key]) for r in group) / len(group) if group else None

    times = sorted(r["elapsedMs"] for r in rows)
    return dict(
        hitAt4=rate(positive, "rank"),
        sourceMatch=rate(positive, "grounded"),
        abstention=rate(negative, "passed"),
        p95Ms=times[math.ceil(0.95 * len(times)) - 1],
        passed=all(r["passed"] for r in rows),
        cases=rows,
    )


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.live:
        from imhear_agent.clients.provider import ChatCompletionsClient
        from imhear_agent.clients.settings import LLMSettings

        async with ChatCompletionsClient(LLMSettings.from_env()) as llm:
            report = await evaluate(CASES[:2], search, datetime.now(UTC), llm)
    else:
        report = await evaluate()
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
