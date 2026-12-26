from __future__ import annotations

from typing import Any
import httpx
from loguru import logger
from .config import settings


class MoneyBackendClient:
    """Async REST client for the Go money-backend service."""

    def __init__(self, base_url: str | None = None, token: str | None = None):
        self.base_url = (base_url or settings.MONEY_API_URL).rstrip("/")
        self.token = token or settings.MONEY_API_TOKEN

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        return h

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.request(
                method,
                url,
                params={k: v for k, v in (params or {}).items() if v is not None and v != ""},
                json=json_body,
                headers=self._headers(idempotency_key),
            )
            try:
                data = resp.json()
            except Exception:
                data = {"raw": resp.text}
            if resp.status_code >= 400:
                logger.warning("money-backend {} {} -> {}: {}", method, path, resp.status_code, data)
                return {"error": data, "status_code": resp.status_code}
            return data

    async def list_accounts(self) -> list[dict[str, Any]]:
        res = await self._request("GET", "/v1/accounts", params={"bootstrap": "true"})
        return res.get("accounts", [])

    async def list_categories(self) -> list[dict[str, Any]]:
        res = await self._request("GET", "/v1/categories")
        return res.get("categories", [])

    async def create_transaction(
        self, payload: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "POST", "/v1/transactions", json_body=payload, idempotency_key=idempotency_key
        )

    async def reverse_transaction(self, tx_id: str, reason: str = "Reversed via voice") -> dict[str, Any]:
        return await self._request(
            "POST", f"/v1/transactions/{tx_id}/reverse", json_body={"reason": reason}
        )

    async def search_transactions(
        self,
        *,
        q: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        tx_type: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/v1/transactions",
            params={"q": q, "from": from_date, "to": to_date, "tx_type": tx_type, "limit": limit},
        )

    async def get_daily_summary(self, date_str: str | None = None) -> dict[str, Any]:
        return await self._request("GET", "/v1/summary/daily", params={"date": date_str})

    async def get_period_summary(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "GET", "/v1/summary/period", params={"from": from_date, "to": to_date}
        )

    async def get_budget_status(self, period: str | None = None) -> dict[str, Any]:
        return await self._request("GET", "/v1/budgets/status", params={"period": period})

    async def create_budget(
        self, payload: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "POST", "/v1/budgets", json_body=payload, idempotency_key=idempotency_key
        )

    async def get_safe_to_spend(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/safe-to-spend")

    async def get_insights(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/insights")

    async def check_affordability(self, item_name: str, amount_paise: int) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/affordability/check",
            json_body={"item_name": item_name, "amount_paise": amount_paise},
        )

    async def list_goals(self) -> list[dict[str, Any]]:
        res = await self._request("GET", "/v1/goals")
        return res.get("goals", [])

    async def create_goal(
        self, payload: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "POST", "/v1/goals", json_body=payload, idempotency_key=idempotency_key
        )

    async def simulate_goal(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/v1/goals/simulate", json_body=payload)

    async def allocate_goal(
        self,
        goal_id: str,
        amount_paise: int,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/goals/{goal_id}/allocate",
            json_body={"amount_paise": amount_paise, "dry_run": dry_run},
            idempotency_key=idempotency_key,
        )

    async def simulate_savings(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._request("POST", "/v1/savings/simulate", json_body={"items": items})

    async def resolve_category_id(self, category_name: str | None) -> str | None:
        cats = await self.list_categories()
        if not cats:
            return None
        target = (category_name or "").strip().lower()
        if not target:
            for c in cats:
                if c.get("name", "").lower() == "other":
                    return c.get("id")
            return cats[0].get("id")
        for c in cats:
            if c.get("name", "").lower() == target:
                return c.get("id")
        for c in cats:
            name_low = c.get("name", "").lower()
            if target in name_low or name_low in target:
                return c.get("id")
        for c in cats:
            if c.get("name", "").lower() == "other":
                return c.get("id")
        return cats[0].get("id")

    async def resolve_account_id(self, payment_method: str | None) -> str | None:
        accs = await self.list_accounts()
        if not accs:
            return None
        pm = (payment_method or "").strip().upper()
        for a in accs:
            if pm and (a.get("type", "").upper() == pm or pm in a.get("name", "").upper()):
                return a.get("id")
        for a in accs:
            if a.get("type") == "UPI":
                return a.get("id")
        return accs[0].get("id")


money_client = MoneyBackendClient()
