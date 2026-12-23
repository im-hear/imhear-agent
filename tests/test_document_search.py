import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest

from imhear_agent.clients import documents as docs


def test_embedding_rejects_changed_model_and_bad_dimension():
    for digest in ("unknown", docs.DIGEST):

        def reply(request, digest=digest):
            return httpx.Response(
                200,
                json={
                    "models": [{"name": docs.MODEL, "digest": digest}],
                    "model": docs.MODEL,
                    "embeddings": [[1]],
                },
            )

        with pytest.raises(ValueError):
            asyncio.run(docs.embed("공시", httpx.MockTransport(reply)))


def test_empty_search_and_bound_parameters(monkeypatch):
    monkeypatch.setenv("DOCUMENT_PG_PASSWORD", "test")
    monkeypatch.setattr(docs, "embed", AsyncMock(return_value="[1]"))
    connection = AsyncMock()
    db = connection.return_value.__aenter__.return_value
    db.execute.return_value.fetchall.return_value = []
    monkeypatch.setattr(docs.psycopg.AsyncConnection, "connect", connection)
    req = docs.Search(
        query="공시",
        symbol="005930",
        source="opendart",
        cutoff=datetime(2026, 12, 20, 16, tzinfo=UTC),
        days=1,
    )
    assert asyncio.run(docs.search(req)) == []
    params = db.execute.call_args.args[1]
    assert params["sources"] == ["opendart"]
    assert params["start"] == params["end"] == docs.date(2026, 12, 21)
    assert "read_only=on" in connection.call_args.kwargs["options"]
