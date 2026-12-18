"""Evidence travels with each fact or claim."""

from typing import Annotated

from pydantic import Field, HttpUrl

from .common import AgentResponse, Contract, Text, Timestamp
from .context import AgentContext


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

    def check_context(self, context: AgentContext) -> None:
        quote = context.quote
        for fact in self.facts:
            if fact.as_of > context.cutoff_at:
                raise ValueError("Market fact after cutoff")
            if fact.name == "price" and (
                quote is None
                or fact.source_ref != quote.quote_snapshot_id
                or fact.source != quote.source
                or fact.value != quote.price
                or fact.unit != quote.currency
                or fact.as_of != quote.as_of
            ):
                raise ValueError("Current price must match the quote snapshot")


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

    def check_context(self, context: AgentContext) -> None:
        if any(
            max(ref.published_at, ref.collected_at) > context.cutoff_at
            for claim in self.claims
            for ref in claim.evidence
        ):
            raise ValueError("Document unavailable at cutoff")


MarketResponse = AgentResponse[MarketAnalysis]
NewsResponse = AgentResponse[NewsAnalysis]
