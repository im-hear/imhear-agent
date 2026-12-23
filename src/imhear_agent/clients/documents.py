"""Read only the current, already indexed evidence available at the request cutoff."""

import json
import math
import os
from datetime import date, timedelta
from typing import Literal, Self

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import Field, HttpUrl, model_validator

from imhear_agent.schemas.common import KST, Contract, Symbol, Text, Timestamp

MODEL = "bge-m3:latest"
DIGEST = "7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab"
Source = Literal["wikinews", "opendart", "policy"]
SourceFilter = Literal["wikinews", "opendart", "policy", "news"]


def sources_for(source):
    if source == "news":
        return ["wikinews", "policy"]
    return [source] if source else ["opendart", "wikinews", "policy"]


class Hit(Contract):
    document_id: Text
    ordinal: int = Field(ge=0)
    revision: int = Field(gt=0)
    symbol: Symbol
    source: Source
    url: HttpUrl
    license: Text
    published_date: date
    published_at: Timestamp | None
    collected_at: Timestamp
    total_text: Text | None = Field(default=None, max_length=800, repr=False)
    total_ordinal: int | None = Field(default=None, ge=0)
    opening: Text | None = Field(default=None, max_length=800, repr=False)
    content: Text = Field(max_length=800, repr=False)

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        url = self.url
        if url.scheme != "https" or url.port != 443 or url.username or url.password:
            raise ValueError("Invalid document origin")
        if self.source == "opendart":
            receipt = self.document_id.removeprefix("dart:")
            if (
                not self.document_id.startswith("dart:")
                or len(receipt) != 14
                or not receipt.isdigit()
                or str(url) != f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}"
            ):
                raise ValueError("Mismatched filing")
        elif self.source == "policy":
            number = str(url).removeprefix("https://www.korea.kr/news/policyNewsView.do?newsId=")
            if (
                len(number) != 9
                or not number.isascii()
                or not number.isdigit()
                or self.document_id != f"policy:{number}:{self.symbol}"
                or self.license != "KOGL-1 (대한민국 정책브리핑)"
            ):
                raise ValueError("Invalid policy news")
        elif (
            url.host not in {"en.wikinews.org", "ko.wikinews.org"}
            or not url.path.startswith("/wiki/")
            or not self.document_id.startswith("wikinews:")
        ):
            raise ValueError("Invalid article")
        return self


class Search(Contract):
    query: Text = Field(max_length=500, repr=False)
    symbol: Symbol
    cutoff: Timestamp
    days: int = Field(default=30, ge=1, le=366)
    source: SourceFilter | None = None
    limit: int = Field(default=4, ge=1, le=5)


async def embed(query: str, transport=None) -> str:
    port = int(os.getenv("RAG_OLLAMA_PORT", "11434"))
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=6, transport=transport
    ) as client:
        tags = (await client.get("/api/tags")).raise_for_status().json()
        if not any(m["name"] == MODEL and m["digest"] == DIGEST for m in tags["models"]):
            raise ValueError("Unexpected embedding model")
        result = (
            (
                await client.post(
                    "/api/embed", json={"model": MODEL, "input": [query], "truncate": False}
                )
            )
            .raise_for_status()
            .json()
        )
        (vector,) = result["embeddings"]
        if (
            result["model"] != MODEL
            or len(vector) != 1024
            or not all(type(x) in (int, float) and -1 <= x <= 1 for x in vector)
            or not 0.99 <= math.hypot(*vector) <= 1.01
        ):
            raise ValueError("Invalid query embedding")
        return json.dumps(vector)


_SQL = """
WITH ranked AS (
 SELECT document_id,revision,symbol,source,url,license,published_date,published_at,
        collected_at,content,ordinal,embedding <=> %(vector)s::vector AS distance
 FROM public.rag_search
 WHERE symbol=%(symbol)s AND model_version=%(model)s AND chunk_version=1
 AND source=ANY(%(sources)s) AND published_date BETWEEN %(start)s AND %(end)s
 AND (published_at IS NULL OR published_at<=%(cutoff)s)
 AND collected_at<=%(cutoff)s AND prepared_at<=%(cutoff)s AND indexed_at<=%(cutoff)s
), best AS (
 SELECT * FROM (
  SELECT DISTINCT ON (document_id) * FROM ranked ORDER BY document_id,distance,ordinal
 ) per_doc ORDER BY distance,published_date DESC,document_id LIMIT %(limit)s
)
SELECT b.document_id,b.revision,b.symbol,b.source,b.url,b.license,b.published_date,
       b.published_at,b.collected_at,b.content,b.ordinal,first_chunk.content AS opening,
       totals.content AS total_text,totals.ordinal AS total_ordinal
FROM best b LEFT JOIN ranked first_chunk
  ON b.source='opendart' AND b.ordinal<>0 AND first_chunk.ordinal=0
  AND first_chunk.document_id=b.document_id AND first_chunk.revision=b.revision
LEFT JOIN LATERAL (
 SELECT t.content,t.ordinal FROM ranked t
 WHERE b.source='opendart' AND t.document_id=b.document_id AND t.revision=b.revision
 AND strpos(chr(10)||t.content,chr(10)||'계'||chr(10)||'-'||chr(10))>0
 ORDER BY t.ordinal LIMIT 1
) totals ON true
ORDER BY b.distance,b.published_date DESC,b.document_id
"""


async def search(request: Search) -> list[Hit]:
    password = os.environ["DOCUMENT_PG_PASSWORD"]
    if not password:
        raise ValueError("Missing document reader")
    end = request.cutoff.astimezone(KST).date()
    params = dict(
        vector=await embed(request.query),
        symbol=request.symbol,
        model=f"{MODEL}@{DIGEST}",
        sources=sources_for(request.source),
        start=end - timedelta(days=request.days - 1),
        end=end,
        cutoff=request.cutoff,
        limit=request.limit,
    )
    async with await psycopg.AsyncConnection.connect(
        host=os.getenv("DOCUMENT_PG_HOST", "127.0.0.1"),
        port=int(os.getenv("DOCUMENT_PG_PORT", "15432")),
        dbname=os.getenv("DOCUMENT_PG_DATABASE", "imhear_documents"),
        user="document_reader",
        password=password,
        connect_timeout=3,
        sslmode=os.getenv("DOCUMENT_PG_SSLMODE", "prefer"),
        options="-c default_transaction_read_only=on -c statement_timeout=3000",
        row_factory=dict_row,
    ) as db:
        rows = await (await db.execute(_SQL, params)).fetchall()
    return [Hit.model_validate(row) for row in rows]
