from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from loguru import logger

from .money_client import MoneyBackendClient, money_client

_CONFIRM_PHRASE_RE = re.compile(
    r"^\s*(?:yes|yep|yeah|ok|okay|sure|confirm|save|save it|approve|haan|ha|han|ji|kar do|save kar do|save कर दो|हाँ|हां|ठीक है|theek hai|bilkul|done|go ahead)\b",
    re.IGNORECASE,
)


def is_explicit_confirmation(text: str) -> bool:
    """Return True when the user's utterance is an explicit confirmation/save command."""
    return bool(text and _CONFIRM_PHRASE_RE.match(text.strip()))


@dataclass
class PendingAction:
    id: str
    kind: str  # "transactions" | "budget" | "goal" | "goal_allocation" | "reversal"
    summary: str
    payload: dict[str, Any]
    confirm_count: int = 0
    created_turn: int = 0
    last_confirm_turn: int = -1
    drafts: list[dict[str, Any]] = field(default_factory=list)


class PendingActionState:
    """Server-enforced SINGLE CONFIRMATION state machine for every write action.

    No transaction, budget, goal, allocation, or reversal can mutate SQLite until:
      1. It is prepared (confirm_count = 0)
      2. The user confirms ONCE on a new turn (or clicks Approve in UI -> executes!)
    """

    def __init__(self, client: MoneyBackendClient | None = None):
        self.client = client or money_client
        self.current: PendingAction | None = None
        self.turn_counter: int = 0
        self.last_user_text: str = ""

    def next_turn(self, user_text: str = "") -> int:
        self.turn_counter += 1
        if user_text:
            self.last_user_text = user_text
        return self.turn_counter

    def stage(
        self,
        *,
        kind: str,
        summary: str,
        payload: dict[str, Any],
        drafts: list[dict[str, Any]] | None = None,
    ) -> PendingAction:
        action = PendingAction(
            id=f"pnd_{uuid.uuid4().hex[:10]}",
            kind=kind,
            summary=summary,
            payload=payload,
            confirm_count=0,
            created_turn=self.turn_counter,
            last_confirm_turn=-1,
            drafts=drafts or [],
        )
        self.current = action
        logger.info("Staged pending action {} ({}): {}", action.id, kind, summary)
        return action

    def discard(self) -> PendingAction | None:
        prev = self.current
        self.current = None
        if prev:
            logger.info("Discarded pending action {}", prev.id)
        return prev

    async def advance_confirmation(self, *, force_ui_approve: bool = False) -> dict[str, Any]:
        """Advance confirmation by one step, or execute directly on explicit UI button click."""
        if not self.current:
            return {
                "status": "no_pending_action",
                "message": "There is no pending draft or action waiting for confirmation.",
            }

        action = self.current

        if not force_ui_approve:
            # Block LLM from calling confirm in the same turn that created it!
            if self.turn_counter <= action.created_turn:
                return {
                    "status": "requires_confirmation",
                    "pending_id": action.id,
                    "summary": action.summary,
                    "confirmation_step": 0,
                    "message": (
                        f"Ask the user to confirm once: {action.summary}. "
                        "Do NOT call confirm_pending_action until the user replies."
                    ),
                }

            action.confirm_count += 1
            action.last_confirm_turn = self.turn_counter

        # Confirmed once (or explicit UI Approve button) -> COMMIT TO DATABASE!
        result = await self._execute(action)
        if "error" not in result and not result.get("errors"):
            self.current = None
        return {
            "status": "committed" if not result.get("errors") and "error" not in result else "error",
            "pending_id": action.id,
            "kind": action.kind,
            "summary": action.summary,
            "result": result,
        }

    async def _execute(self, action: PendingAction) -> dict[str, Any]:
        if action.kind == "transactions":
            saved: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []
            for idx, d in enumerate(action.drafts):
                amount_paise = int(d.get("amount_paise") or 0)
                if amount_paise <= 0:
                    errors.append({"draft": d, "error": "amount_paise must be positive"})
                    continue
                acc_id = await self.client.resolve_account_id(d.get("payment_method"))
                cat_id = await self.client.resolve_category_id(d.get("category", "Other"))
                if not acc_id:
                    errors.append({"draft": d, "error": "no account found in money-backend"})
                    continue
                payload = {
                    "tx_type": d.get("tx_type", "EXPENSE"),
                    "account_id": acc_id,
                    "category_id": cat_id,
                    "counterparty": d.get("description", "Expense"),
                    "total_amount_paise": amount_paise,
                    "occurred_at": d.get("occurred_at") or date.today().isoformat(),
                    "note": d.get("notes") or d.get("description", ""),
                    "source": "MANUAL",
                }
                idem = f"{action.id}-{idx}"
                res = await self.client.create_transaction(payload, idempotency_key=idem)
                if "error" in res:
                    errors.append({"draft": d, "error": res["error"]})
                else:
                    saved.append(res)
            return {"saved_count": len(saved), "saved": saved, "errors": errors}

        if action.kind == "budget":
            p = action.payload
            cat_id = None
            if p.get("category_name") and p["category_name"].lower() not in ("overall", "all", "monthly"):
                cat_id = await self.client.resolve_category_id(p["category_name"])
            body = {
                "category_id": cat_id,
                "cadence": p.get("cadence", "MONTHLY"),
                "cap_paise": int(p["cap_paise"]),
                "enforcement": p.get("enforcement", "SOFT"),
                "rollover_policy": p.get("rollover_policy", "NONE"),
                "sweep_goal_id": p.get("sweep_goal_id"),
            }
            return await self.client.create_budget(body, idempotency_key=action.id)

        if action.kind == "goal":
            p = action.payload
            body = {
                "name": p["name"],
                "target_amount_paise": int(p["target_amount_paise"]),
                "current_amount_paise": int(p.get("current_amount_paise", 0)),
                "target_date": p.get("target_date"),
            }
            return await self.client.create_goal(body, idempotency_key=action.id)

        if action.kind == "goal_allocation":
            p = action.payload
            return await self.client.allocate_goal(
                p["goal_id"], int(p["amount_paise"]), dry_run=False, idempotency_key=action.id
            )

        if action.kind == "reversal":
            p = action.payload
            return await self.client.reverse_transaction(
                p["tx_id"], reason=p.get("reason", "Reversed via voice")
            )

        return {"error": f"unknown pending action kind: {action.kind}"}
