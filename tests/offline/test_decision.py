"""A scripted handoff, without an investment strategy."""

import asyncio
import json

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.schemas import Decision, DecisionRequest, DecisionResponse
from imhear_agent.workflows.agent import DecisionAgent


class SampleDecision(DecisionAgent):
    async def _run(self, request: DecisionRequest) -> DecisionResponse:
        ctx = request.context
        evidence = request.model_dump_json(include={"market", "news"})
        reply = await self.llm.generate_structured(
            LLMRequest(messages=(Message(role="user", content=evidence),)), schema=Decision
        )
        return DecisionResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="SUCCESS",
            result=reply.result,
        )


def test_decision(decision_request, decision_tools, decision_llm):
    agent = SampleDecision(llm=decision_llm, tools=decision_tools)
    response = asyncio.run(agent.run(decision_request))
    assert response.status == "SUCCESS"
    assert response.result.decision == "HOLD"
    assert response.result.evidence_refs == ("quote-1", "doc-1@1")
    (call,) = decision_llm.calls
    assert json.loads(call.request.messages[0].content) == decision_request.model_dump(
        mode="json", include={"market", "news"}
    )
    assert not call.request.tools
