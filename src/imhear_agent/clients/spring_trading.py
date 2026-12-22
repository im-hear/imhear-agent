"""Spring transport using an authenticated, per-user HTTP session."""

from uuid import UUID

import httpx

from imhear_agent.tools.contracts import ToolAccessDenied, ToolExecutionError, ToolOutputError
from imhear_agent.tools.trading import AccountBinding


class SpringTradingPort:
    def __init__(self, client: httpx.AsyncClient, token: str, binding: AccountBinding):
        self._client = client
        self._token = token
        self._binding = binding
        self._path = f"/api/v1/accounts/{UUID(binding.account_id)}"

    @property
    def binding(self) -> AccountBinding:
        return self._binding

    @staticmethod
    async def _json(client, method, path, **kwargs):
        try:
            response = await client.request(method, path, follow_redirects=False, **kwargs)
            if response.status_code in {401, 403, 404}:
                raise ToolAccessDenied()
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            raise ToolExecutionError() from exc
        except ValueError as exc:
            raise ToolOutputError() from exc

    @classmethod
    async def bind(
        cls, client: httpx.AsyncClient, token: str, *, account_id: UUID, snapshot_id: str
    ):
        headers = {"Authorization": f"Bearer {token}"}
        member = await cls._json(client, "GET", "/api/v1/members/me", headers=headers)
        accounts = await cls._json(client, "GET", "/api/v1/accounts", headers=headers)
        if not isinstance(member, dict) or not isinstance(accounts, list):
            raise ToolOutputError()
        try:
            member_id = str(UUID(member["id"]))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ToolOutputError() from exc
        if not any(
            isinstance(row, dict)
            and row.get("accountId") == str(account_id)
            and row.get("environment") == "paper"
            and row.get("source") == "kiwoom-rest"
            and row.get("currency") == "KRW"
            for row in accounts
        ):
            raise ToolAccessDenied()
        return cls(client, token, AccountBinding(member_id, str(account_id), snapshot_id))

    async def _get(self, path, **kwargs):
        return await self._json(
            self._client, "GET", path, headers={"Authorization": f"Bearer {self._token}"}, **kwargs
        )

    async def check_order(self, terms):
        return await self._get(self._path + "/order-capacity", params=terms)

    async def get_order(self, number):
        history = await self._get(self._path + "/orders")
        if not isinstance(history, dict) or history.get("accountId") != self.binding.account_id:
            raise ToolOutputError()
        orders = history.get("orders")
        if not isinstance(orders, list):
            raise ToolOutputError()
        for order in orders:
            if isinstance(order, dict) and order.get("orderNumber") == number:
                return {**order, "accountId": self.binding.account_id}
        return None

    async def create_draft(self, body, *, key):
        csrf = await self._get("/api/v1/auth/csrf")
        if not isinstance(csrf, dict) or csrf.get("headerName") != "X-CSRF-TOKEN":
            raise ToolOutputError()
        token = csrf.get("token")
        if (
            not isinstance(token, str)
            or not token
            or len(token) > 512
            or not token.isascii()
            or not token.isprintable()
        ):
            raise ToolOutputError()
        return await self._json(
            self._client,
            "POST",
            self._path + "/order-drafts",
            headers={
                "Authorization": f"Bearer {self._token}",
                "X-CSRF-TOKEN": token,
                "Idempotency-Key": str(UUID(key)),
            },
            json=body,
        )
