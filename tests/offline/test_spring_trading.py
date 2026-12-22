import asyncio
from uuid import UUID

import httpx
import pytest

from imhear_agent.clients.spring_trading import SpringTradingPort
from imhear_agent.tools.contracts import ToolAccessDenied

ACCOUNT = UUID(int=1)
MEMBER = UUID(int=2)


@pytest.mark.parametrize("environment", ["paper", "live"])
def test_spring_binding_and_csrf_draft(environment):
    sent = []

    def spring(request):
        sent.append(request)
        assert request.headers["Authorization"] == "Bearer test"
        path = request.url.path
        if path == "/api/v1/members/me":
            return httpx.Response(200, json={"id": str(MEMBER)})
        if path == "/api/v1/accounts":
            return httpx.Response(
                200,
                json=[
                    {
                        "accountId": str(ACCOUNT),
                        "source": "kiwoom-rest",
                        "currency": "KRW",
                        "environment": environment,
                    }
                ],
            )
        if path == "/api/v1/auth/csrf":
            return httpx.Response(
                200,
                headers={"Set-Cookie": "csrf=bound; Path=/"},
                json={"headerName": "X-CSRF-TOKEN", "token": "bound"},
            )
        assert path == f"/api/v1/accounts/{ACCOUNT}/order-drafts"
        assert request.headers["X-CSRF-TOKEN"] == "bound"
        assert request.headers["Idempotency-Key"] == str(UUID(int=3))
        assert request.headers["Cookie"] == "csrf=bound"
        return httpx.Response(201, json={"status": "DRAFT"})

    async def run():
        async with httpx.AsyncClient(
            base_url="http://localhost:8184", transport=httpx.MockTransport(spring)
        ) as client:
            if environment == "live":
                with pytest.raises(ToolAccessDenied):
                    await SpringTradingPort.bind(
                        client, "test", account_id=ACCOUNT, snapshot_id="s"
                    )
                assert len(sent) == 2
                return
            port = await SpringTradingPort.bind(client, "test", account_id=ACCOUNT, snapshot_id="s")
            assert port.binding.member_id == str(MEMBER)
            assert await port.create_draft({}, key=str(UUID(int=3))) == {"status": "DRAFT"}
            assert len(sent) == 4

    asyncio.run(run())
