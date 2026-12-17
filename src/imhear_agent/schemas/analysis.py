"""Evidence travels with each fact or claim."""

from typing import Annotated

from pydantic import Field, HttpUrl

from .common import AgentResponse, Contract, Text, Timestamp


class MarketFact(Contract):
    name: Text
    value: Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")]
    unit: Text
    source: Text
    source_ref: Text
    as_of: Timestamp


class MarketAnalysis(Contract):
    facts: tuple[MarketFact, ...] = Field(min_length=1)
    interpretation: Text
    risks: tuple[Text, ...]
    uncertainties: tuple[Text, ...]


class DocumentEvidence(Contract):
    document_id: Text
    version: Text
    source: Text
    url: HttpUrl
    published_at: Timestamp
    collected_at: Timestamp


class NewsClaim(Contract):
    claim: Text
    evidence: tuple[DocumentEvidence, ...] = Field(min_length=1)


class NewsAnalysis(Contract):
    claims: tuple[NewsClaim, ...] = Field(min_length=1)
    risks: tuple[Text, ...]
    uncertainties: tuple[Text, ...]


MarketResponse = AgentResponse[MarketAnalysis]
NewsResponse = AgentResponse[NewsAnalysis]
