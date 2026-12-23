import asyncio
from unittest.mock import AsyncMock

from benchmarks.rag import CASES, corpus, evaluate


def test_replay_regression():
    report = asyncio.run(evaluate())
    assert report["passed"]
    assert report["hitAt4"] == report["sourceMatch"] == report["abstention"] == 1
    assert report["p95Ms"] >= 0


def test_wrong_document_is_not_a_grounded_answer():
    hit = next(corpus()).model_copy(
        update={
            "document_id": "dart:20261221000000",
            "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261221000000",
        }
    )
    report = asyncio.run(evaluate(CASES[:1], AsyncMock(return_value=[hit])))
    assert not report["passed"]
    assert report["hitAt4"] == report["sourceMatch"] == 0


def test_timeout_is_not_valid_abstention():
    report = asyncio.run(evaluate(CASES[3:4], AsyncMock(side_effect=TimeoutError())))
    assert report["abstention"] == 0 and not report["passed"]
