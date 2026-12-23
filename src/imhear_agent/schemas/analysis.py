"""Evidence travels with each fact or claim."""

from datetime import date
from typing import Annotated, Self

from pydantic import Field, HttpUrl, model_validator

from .common import KST, AgentResponse, Contract, Text, Timestamp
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
    published_at: Timestamp | None
    collected_at: Timestamp
    published_date: date | None = None
    license: Text | None = None
    ordinal: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_publication(self) -> Self:
        if not self.published_at and not self.published_date:
            raise ValueError("Missing publication date")
        return self


class NewsClaim(Contract):
    claim: Text
    evidence: tuple[DocumentEvidence, ...] = Field(min_length=1)


class NewsAnalysis(Contract):
    claims: tuple[NewsClaim, ...] = Field(min_length=1)
    risks: tuple[Text, ...]
    uncertainties: tuple[Text, ...]

    def check_context(self, context: AgentContext) -> None:
        if any(
            ref.collected_at > context.cutoff_at
            or (ref.published_at and ref.published_at > context.cutoff_at)
            or (
                ref.published_date and ref.published_date > context.cutoff_at.astimezone(KST).date()
            )
            for claim in self.claims
            for ref in claim.evidence
        ):
            raise ValueError("Document unavailable at cutoff")


MarketResponse = AgentResponse[MarketAnalysis]
NewsResponse = AgentResponse[NewsAnalysis]
