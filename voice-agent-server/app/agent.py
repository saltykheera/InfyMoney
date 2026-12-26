from __future__ import annotations

import json
import re
import uuid
from datetime import date
from typing import Any, Awaitable, Callable

from fastapi import WebSocket
from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    LLMFullResponseEndFrame,
    LLMRunFrame,
    TextFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.observers.loggers.metrics_log_observer import MetricsLogObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.sarvam.llm import SarvamLLMService
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.turns.user_start import ExternalUserTurnStartStrategy
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from .audit_store import audit_store
from .config import DEFAULT_VOICES_BY_LANG, settings
from .money_client import money_client
from .pending import PendingActionState, is_explicit_confirmation
from .sarvam_rest import extract_expenses_from_text
from .serializer import BrowserPCMSerializer

_TTS_ID_RE = re.compile(r"TTS request_id=(?P<request_id>\S+?), context_id=(?P<context_id>\S+)")
_tts_sink_installed = False


def install_tts_request_id_sink() -> None:
    global _tts_sink_installed
    if _tts_sink_installed:
        return

    def _capture(message: Any) -> None:
        m = _TTS_ID_RE.search(message.record["message"])
        if m:
            logger.bind(sarvam_tts=True).info("sarvam.tts {}", m.groupdict())

    logger.add(_capture, level="TRACE", filter="pipecat.services.sarvam.tts")
    _tts_sink_installed = True


class TurnTrackingObserver(BaseObserver):
    """Logs STT request IDs, increments PendingActionState turn counter, and audits user turns."""

    def __init__(self, pending: PendingActionState, session_id: str):
        super().__init__()
        self._pending = pending
        self._session_id = session_id

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.source, SarvamRealtimeSTTService):
            return
        frame = data.frame
        if not isinstance(frame, TranscriptionFrame):
            return
        text = (frame.text or "").strip()
        if text:
            self._pending.next_turn(text)
            audit_store.log_event(
                session_id=self._session_id,
                app="paisa",
                turn=self._pending.turn_counter,
                role="user",
                event_type="stt_final",
                content=text,
                metadata={"language": (frame.result or {}).get("language"), "request_id": (frame.result or {}).get("request_id")},
            )
        result = frame.result or {}
        logger.info(
            "sarvam.stt request_id={} lang={} turn={} text={!r}",
            result.get("request_id"),
            result.get("language"),
            self._pending.turn_counter,
            frame.text,
        )


class AssistantTranscriptObserver(BaseObserver):
    """Streams assistant reply text chunks to the browser UI and audits final replies."""

    def __init__(
        self,
        send_event: Callable[[dict[str, Any]], Awaitable[None]],
        session_id: str,
        pending: PendingActionState,
    ):
        super().__init__()
        self._send_event = send_event
        self._session_id = session_id
        self._pending = pending
        self._buffer = ""

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.source, SarvamLLMService):
            return
        if isinstance(data.frame, TextFrame) and data.frame.text:
            self._buffer += data.frame.text
            await self._send_event(
                {
                    "type": "transcript",
                    "role": "assistant",
                    "text": self._buffer,
                    "final": False,
                }
            )
        elif isinstance(data.frame, LLMFullResponseEndFrame) and self._buffer:
            final_text = self._buffer.strip()
            self._buffer = ""
            if final_text:
                audit_store.log_event(
                    session_id=self._session_id,
                    app="paisa",
                    turn=self._pending.turn_counter,
                    role="assistant",
                    event_type="llm_final",
                    content=final_text,
                )
                await self._send_event(
                    {
                        "type": "transcript",
                        "role": "assistant",
                        "text": final_text,
                        "final": True,
                    }
                )


def _build_voice_system_prompt() -> str:
    today_iso = date.today().isoformat()
    return (
        f"Today is {today_iso}. You are PaisaLens, a concise voice-first personal finance assistant for India. "
        "Respond in natural spoken language. Never use markdown, bullet points, newlines, or emoji. "
        "Keep every reply to 1 or 2 short sentences in ONE language matching the user (never ask the same question twice in English and Hindi). "
        "Never repeat what you already said. All *_rupees fields are already in INR rupees. "
        "ALWAYS call tools for real database actions and queries — NEVER guess or invent transactions, balances, or confirmation status. "
        "When the user asks for recent transactions, ALWAYS call get_recent_transactions. "
        "SINGLE CONFIRMATION RULE: "
        "1) As soon as the user asks to log an expense, create/change a goal, create/change a budget, allocate to a goal, or reverse a transaction, "
        "you MUST call the matching draft/prepare tool IMMEDIATELY on that turn — NEVER ask 'save karoon?' or 'confirm?' without having called the tool first. "
        "2) After the tool stages the item, state the item, amount, and deadline ONCE in one short sentence and ask once to confirm. "
        "3) When the user says yes/haan/ok/confirm/save, call confirm_pending_action (or the prepare tool if not yet staged). "
        "4) After status='committed', say ONLY 'Done, saved.' (or 'Save ho gaya.') — NEVER repeat the item, amount, or ledger details. "
        "If the user says no/cancel, call discard_pending_action."
    )


def _build_tools() -> ToolsSchema:
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name="get_recent_transactions",
                description="Fetch the user's most recent confirmed transactions from the database ledger.",
                properties={
                    "limit": {"type": "integer", "description": "How many recent transactions to fetch (default 5, max 20)."},
                    "query": {"type": "string", "description": "Optional search keyword."},
                },
                required=[],
            ),
            FunctionSchema(
                name="draft_expenses",
                description="Extract one or more spoken expenses or income items into pending drafts (requires one user confirmation before saving).",
                properties={
                    "raw_text": {"type": "string", "description": "Exact sentence describing what the user spent or earned."},
                },
                required=["raw_text"],
            ),
            FunctionSchema(
                name="prepare_create_budget",
                description="Stage a new monthly budget schedule for confirmation before saving.",
                properties={
                    "category_name": {"type": "string", "description": "Category name or 'Overall'."},
                    "cap_rupees": {"type": "number", "description": "Monthly budget cap in INR rupees."},
                    "enforcement": {"type": "string", "enum": ["SOFT", "HARD"]},
                    "rollover_policy": {"type": "string", "enum": ["NONE", "CARRY_UNUSED", "SWEEP_TO_GOAL"]},
                },
                required=["cap_rupees"],
            ),
            FunctionSchema(
                name="prepare_create_goal",
                description="Stage a new savings goal for confirmation before saving.",
                properties={
                    "name": {"type": "string"},
                    "target_rupees": {"type": "number"},
                    "current_rupees": {"type": "number"},
                    "target_date": {"type": "string", "description": "Optional YYYY-MM-DD."},
                },
                required=["name", "target_rupees"],
            ),
            FunctionSchema(
                name="prepare_allocate_goal",
                description="Stage allocating money to an existing savings goal for confirmation.",
                properties={
                    "goal_name": {"type": "string"},
                    "amount_rupees": {"type": "number"},
                },
                required=["goal_name", "amount_rupees"],
            ),
            FunctionSchema(
                name="prepare_reverse_transaction",
                description="Stage reversing a transaction (or the latest transaction if omitted) for confirmation.",
                properties={
                    "transaction_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                required=[],
            ),
            FunctionSchema(
                name="confirm_pending_action",
                description="Confirm and commit the currently pending draft/action to SQLite after the user says yes.",
                properties={},
                required=[],
            ),
            FunctionSchema(
                name="discard_pending_action",
                description="Cancel and discard the currently pending draft/action without saving.",
                properties={},
                required=[],
            ),
            FunctionSchema(
                name="get_spending_summary",
                description="Get today's or this month's confirmed spending totals and category breakdown.",
                properties={
                    "scope": {"type": "string", "enum": ["today", "month"]},
                },
                required=["scope"],
            ),
            FunctionSchema(
                name="get_safe_to_spend",
                description="Get active liquid balance, remaining budget, goal commitments, and safe-to-spend amount.",
                properties={},
                required=[],
            ),
            FunctionSchema(
                name="get_budget_status",
                description="Get current monthly budget caps, spending, burn rate, and overspend warnings.",
                properties={},
                required=[],
            ),
            FunctionSchema(
                name="list_goals",
                description="List all active savings goals and their progress.",
                properties={},
                required=[],
            ),
            FunctionSchema(
                name="check_affordability",
                description="Check whether the user can afford a purchase amount in rupees.",
                properties={
                    "item_name": {"type": "string"},
                    "amount_rupees": {"type": "number"},
                },
                required=["item_name", "amount_rupees"],
            ),
            FunctionSchema(
                name="simulate_savings_cut",
                description="Simulate how much cutting a daily/weekly/monthly habit saves per month and year.",
                properties={
                    "category_name": {"type": "string"},
                    "reduction_rupees": {"type": "number"},
                    "frequency": {"type": "string", "enum": ["DAILY", "WEEKLY", "MONTHLY"]},
                },
                required=["category_name", "reduction_rupees", "frequency"],
            ),
        ]
    )


def _paise_to_rupees_view(obj: Any) -> Any:
    """Recursively convert *_paise fields into *_rupees so the LLM never misreads paise as rupees."""
    if isinstance(obj, list):
        return [_paise_to_rupees_view(item) for item in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k.endswith("_paise") and isinstance(v, (int, float)):
                out[k[:-6] + "_rupees"] = round(v / 100, 2)
            else:
                out[k] = _paise_to_rupees_view(v)
        return out
    return obj


def _format_tx_for_llm(txs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for t in txs:
        out.append(
            {
                "id": t.get("id"),
                "description": t.get("counterparty") or t.get("note") or t.get("tx_type"),
                "amount_rupees": (t.get("total_amount_paise") or 0) / 100,
                "type": t.get("tx_type"),
                "category": t.get("category_name") or "Other",
                "account": t.get("account_name") or "",
                "date": str(t.get("occurred_at", ""))[:10],
                "is_reversed": bool(t.get("is_reversed")),
            }
        )
    return out


async def run_voice_session(websocket: WebSocket, language: str | None = None) -> None:
    """Run a real-time Pipecat + Sarvam AI voice session with server-enforced double confirmation."""
    install_tts_request_id_sink()

    if not settings.SARVAM_API_KEY:
        await websocket.send_text(
            json.dumps({"type": "error", "message": "SARVAM_API_KEY is missing on voice-agent-server."})
        )
        await websocket.close(code=1011)
        return

    tts_lang = language if language and language != "auto" else settings.SARVAM_DEFAULT_LANGUAGE
    stt_lang = None if not language or language == "auto" else language
    tts_voice = DEFAULT_VOICES_BY_LANG.get(tts_lang, settings.SARVAM_TTS_VOICE)

    pending = PendingActionState(money_client)
    session_id = f"voice_{uuid.uuid4().hex[:10]}"
    audit_store.start_session(session_id, app="paisa", language=tts_lang)
    system_prompt = _build_voice_system_prompt()

    async def send_event(payload: dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(payload))
        except Exception as exc:
            logger.debug("WS send_event skipped: {}", exc)

    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_in_sample_rate=settings.SARVAM_STT_SAMPLE_RATE,
            audio_out_enabled=True,
            audio_out_sample_rate=settings.SARVAM_TTS_SAMPLE_RATE,
            add_wav_header=False,
            serializer=BrowserPCMSerializer(
                input_sample_rate=settings.SARVAM_STT_SAMPLE_RATE,
                output_sample_rate=settings.SARVAM_TTS_SAMPLE_RATE,
            ),
        ),
    )

    stt = SarvamRealtimeSTTService(
        api_key=settings.SARVAM_API_KEY,
        endpointing="vad",
        sample_rate=settings.SARVAM_STT_SAMPLE_RATE,
        settings=SarvamRealtimeSTTService.Settings(
            model=settings.SARVAM_STT_MODEL,
            language=stt_lang,
            mode="codemix" if stt_lang is None else "transcribe",
            stream_type="fast",
        ),
    )

    tts = SarvamTTSService(
        api_key=settings.SARVAM_API_KEY,
        sample_rate=settings.SARVAM_TTS_SAMPLE_RATE,
        settings=SarvamTTSService.Settings(
            model=settings.SARVAM_TTS_MODEL,
            voice=tts_voice,
            language=tts_lang,
            pace=1.0,
            min_buffer_size=30,
        ),
    )

    llm = SarvamLLMService(
        api_key=settings.SARVAM_API_KEY,
        settings=SarvamLLMService.Settings(
            model=settings.SARVAM_LLM_MODEL,
            reasoning_effort=settings.SARVAM_REASONING_EFFORT,
            system_instruction=system_prompt,
            max_tokens=220,
        ),
    )

    @stt.event_handler("on_connection_error")
    async def on_stt_connection_error(service, error):
        logger.warning("Sarvam realtime STT connection error: {}", error)
        await send_event({"type": "warning", "message": f"STT hiccup: {error}"})

    @stt.event_handler("on_usable_changed")
    async def on_stt_usable_changed(service, usable):
        if not usable:
            logger.error("Sarvam realtime STT became unusable")
            await send_event(
                {"type": "error", "message": "Speech recognition disconnected. Tap mic to reconnect."}
            )

    # --- READ TOOLS ---
    async def handle_recent_transactions(params: FunctionCallParams) -> None:
        limit = int(params.arguments.get("limit") or 5)
        limit = max(1, min(20, limit))
        query = params.arguments.get("query")
        data = await money_client.search_transactions(q=query, limit=limit)
        txs = _format_tx_for_llm(data.get("transactions") or [])
        await send_event(
            {
                "type": "tool_event",
                "tool": "get_recent_transactions",
                "summary": f"Fetched last {len(txs)} transaction(s)",
            }
        )
        await params.result_callback({"count": len(txs), "transactions": txs})

    async def handle_spending_summary(params: FunctionCallParams) -> None:
        scope = str(params.arguments.get("scope", "month"))
        if scope == "today":
            data = await money_client.get_daily_summary(date.today().isoformat())
        else:
            start = date.today().replace(day=1).isoformat()
            data = await money_client.get_period_summary(start, date.today().isoformat())
        await send_event({"type": "tool_event", "tool": "get_spending_summary", "summary": f"Checked {scope} spending"})
        audit_store.log_event(
            session_id=session_id, app="paisa", turn=pending.turn_counter,
            role="tool", event_type="tool_call", tool_name="get_spending_summary",
            content=f"scope={scope}",
        )
        await params.result_callback(_paise_to_rupees_view(data))

    async def handle_safe_to_spend(params: FunctionCallParams) -> None:
        data = await money_client.get_safe_to_spend()
        await send_event({"type": "tool_event", "tool": "get_safe_to_spend", "summary": "Checked safe-to-spend"})
        await params.result_callback(_paise_to_rupees_view(data))

    async def handle_budget_status(params: FunctionCallParams) -> None:
        data = await money_client.get_budget_status(date.today().strftime("%Y-%m"))
        await send_event({"type": "tool_event", "tool": "get_budget_status", "summary": "Checked budgets"})
        await params.result_callback(_paise_to_rupees_view(data))

    async def handle_list_goals(params: FunctionCallParams) -> None:
        goals = await money_client.list_goals()
        await send_event({"type": "tool_event", "tool": "list_goals", "summary": f"Listed {len(goals)} goal(s)"})
        await params.result_callback({"goals": _paise_to_rupees_view(goals)})

    async def handle_affordability(params: FunctionCallParams) -> None:
        item_name = str(params.arguments.get("item_name", "item"))
        rupees = float(params.arguments.get("amount_rupees", 0))
        data = await money_client.check_affordability(item_name, max(1, int(round(rupees * 100))))
        await send_event({"type": "tool_event", "tool": "check_affordability", "summary": f"Checked ₹{rupees:.0f} {item_name}"})
        await params.result_callback(_paise_to_rupees_view(data))

    async def handle_simulate_savings(params: FunctionCallParams) -> None:
        cat = str(params.arguments.get("category_name", "Snacks"))
        rupees = float(params.arguments.get("reduction_rupees", 0))
        freq = str(params.arguments.get("frequency", "DAILY")).upper()
        data = await money_client.simulate_savings(
            [{"category_name": cat, "reduction_paise": max(0, int(round(rupees * 100))), "frequency": freq}]
        )
        await send_event({"type": "tool_event", "tool": "simulate_savings_cut", "summary": f"Simulated {cat} cut"})
        await params.result_callback(_paise_to_rupees_view(data))

    async def _finish_stage(params: FunctionCallParams, action_id: str, summary: str, tool_name: str) -> None:
        # If the user already said "save" / "confirm" on this turn (e.g. after an un-staged discussion),
        # commit immediately so they never have to confirm twice.
        if is_explicit_confirmation(pending.last_user_text):
            res = await pending.advance_confirmation(force_ui_approve=True)
            if res.get("status") == "committed":
                await send_event({"type": "draft_saved", "pending_id": action_id, "kind": res.get("kind"), "summary": summary})
                await send_event({"type": "tool_event", "tool": tool_name, "summary": "Saved to database"})
                audit_store.log_event(
                    session_id=session_id, app="paisa", turn=pending.turn_counter,
                    role="tool", event_type="commit", tool_name=tool_name, content=summary,
                )
                await params.result_callback({"status": "committed", "instruction": "Reply ONLY 'Done, saved.' without repeating any details."})
                return
        await params.result_callback({
            "pending_id": action_id,
            "summary": summary,
            "status": "awaiting_confirmation",
            "instruction": "State this once in one short sentence and ask once to confirm.",
        })

    # --- WRITE PREPARE TOOLS (single confirmation before committing!) ---
    async def handle_draft_expenses(params: FunctionCallParams) -> None:
        raw_text = str(params.arguments.get("raw_text", ""))
        drafts, extractor = await extract_expenses_from_text(raw_text)
        if not drafts:
            await params.result_callback({"status": "no_amount_found", "message": "Ask the user for the amount and item."})
            return
        draft_dicts = [d.model_dump() for d in drafts]
        total_rs = sum(d.amount_paise for d in drafts) / 100
        summary = ", ".join(
            f"{d.description} ₹{d.amount_paise / 100:g} ({d.category}{', ' + d.payment_method if d.payment_method else ''})"
            for d in drafts
        ) + f" — total ₹{total_rs:g}"
        action = pending.stage(kind="transactions", summary=summary, payload={}, drafts=draft_dicts)
        await send_event(
            {
                "type": "draft_expenses",
                "pending_id": action.id,
                "drafts": draft_dicts,
                "summary": summary,
                "extractor": extractor,
                "source_text": raw_text,
            }
        )
        await send_event(
            {"type": "tool_event", "tool": "draft_expenses", "summary": f"Staged {len(draft_dicts)} draft(s)"}
        )
        await _finish_stage(params, action.id, summary, "draft_expenses")

    async def handle_prepare_budget(params: FunctionCallParams) -> None:
        cat = str(params.arguments.get("category_name") or "Overall")
        cap_rs = float(params.arguments.get("cap_rupees") or 0)
        cap_paise = int(round(cap_rs * 100))
        if cap_paise <= 0:
            await params.result_callback({"error": "cap_rupees must be positive"})
            return
        enf = str(params.arguments.get("enforcement") or "SOFT").upper()
        roll = str(params.arguments.get("rollover_policy") or "NONE").upper()
        summary = f"Create {enf} monthly budget for {cat} capped at ₹{cap_rs:g}"
        action = pending.stage(
            kind="budget",
            summary=summary,
            payload={"category_name": cat, "cap_paise": cap_paise, "enforcement": enf, "rollover_policy": roll},
        )
        await send_event({"type": "tool_event", "tool": "prepare_create_budget", "summary": f"Staged budget: {cat} ₹{cap_rs:g}"})
        audit_store.log_event(
            session_id=session_id, app="paisa", turn=pending.turn_counter,
            role="tool", event_type="stage_action", tool_name="prepare_create_budget",
            content=summary,
        )
        await _finish_stage(params, action.id, summary, "prepare_create_budget")

    async def handle_prepare_goal(params: FunctionCallParams) -> None:
        name = str(params.arguments.get("name") or "").strip()
        target_rs = float(params.arguments.get("target_rupees") or 0)
        current_rs = float(params.arguments.get("current_rupees") or 0)
        if not name or target_rs <= 0:
            await params.result_callback({"error": "name and positive target_rupees required"})
            return
        summary = f"Create savings goal '{name}' with target ₹{target_rs:g} (saved ₹{current_rs:g})"
        action = pending.stage(
            kind="goal",
            summary=summary,
            payload={
                "name": name,
                "target_amount_paise": int(round(target_rs * 100)),
                "current_amount_paise": max(0, int(round(current_rs * 100))),
                "target_date": params.arguments.get("target_date"),
            },
        )
        await send_event({"type": "tool_event", "tool": "prepare_create_goal", "summary": f"Staged goal: {name}"})
        audit_store.log_event(
            session_id=session_id, app="paisa", turn=pending.turn_counter,
            role="tool", event_type="stage_action", tool_name="prepare_create_goal",
            content=summary,
        )
        await _finish_stage(params, action.id, summary, "prepare_create_goal")

    async def handle_prepare_allocate_goal(params: FunctionCallParams) -> None:
        goal_name = str(params.arguments.get("goal_name") or "").strip()
        amount_rs = float(params.arguments.get("amount_rupees") or 0)
        goals = await money_client.list_goals()
        match = next((g for g in goals if goal_name.lower() in g.get("name", "").lower()), None)
        if not match:
            await params.result_callback({"error": f"Goal '{goal_name}' not found", "available_goals": [g.get("name") for g in goals]})
            return
        summary = f"Allocate ₹{amount_rs:g} to goal '{match['name']}'"
        action = pending.stage(
            kind="goal_allocation",
            summary=summary,
            payload={"goal_id": match["id"], "amount_paise": int(round(amount_rs * 100))},
        )
        await send_event({"type": "tool_event", "tool": "prepare_allocate_goal", "summary": summary})
        audit_store.log_event(
            session_id=session_id, app="paisa", turn=pending.turn_counter,
            role="tool", event_type="stage_action", tool_name="prepare_allocate_goal",
            content=summary,
        )
        await _finish_stage(params, action.id, summary, "prepare_allocate_goal")

    async def handle_prepare_reverse(params: FunctionCallParams) -> None:
        tx_id = params.arguments.get("transaction_id")
        reason = str(params.arguments.get("reason") or "Reversed via voice")
        data = await money_client.search_transactions(limit=5)
        txs = [t for t in (data.get("transactions") or []) if not t.get("is_reversed") and t.get("tx_type") != "REVERSAL"]
        target = next((t for t in txs if t["id"] == tx_id), txs[0] if txs else None)
        if not target:
            await params.result_callback({"error": "No reversible transaction found."})
            return
        amt_rs = (target.get("total_amount_paise") or 0) / 100
        summary = f"Reverse '{target.get('counterparty') or target.get('tx_type')}' (₹{amt_rs:g})"
        action = pending.stage(
            kind="reversal",
            summary=summary,
            payload={"tx_id": target["id"], "reason": reason},
        )
        await send_event({"type": "tool_event", "tool": "prepare_reverse_transaction", "summary": summary})
        audit_store.log_event(
            session_id=session_id, app="paisa", turn=pending.turn_counter,
            role="tool", event_type="stage_action", tool_name="prepare_reverse_transaction",
            content=summary,
        )
        await _finish_stage(params, action.id, summary, "prepare_reverse_transaction")

    async def handle_confirm_pending(params: FunctionCallParams) -> None:
        res = await pending.advance_confirmation(force_ui_approve=False)
        status = res.get("status")
        pid = res.get("pending_id")
        if status == "requires_second_confirmation":
            await send_event(
                {
                    "type": "confirmation_stage",
                    "pending_id": pid,
                    "stage": "confirm_2",
                    "summary": res.get("summary"),
                }
            )
            await send_event({"type": "tool_event", "tool": "confirm_pending_action", "summary": "Confirmed 1/2 — awaiting final yes"})
        elif status == "committed":
            await send_event(
                {
                    "type": "draft_saved",
                    "pending_id": pid,
                    "kind": res.get("kind"),
                    "summary": res.get("summary"),
                }
            )
            await send_event({"type": "tool_event", "tool": "confirm_pending_action", "summary": "Saved to database"})
        elif status == "error":
            await send_event({"type": "error", "message": f"Save failed: {res.get('result')}"})
        # Avoid repeating the full ledger summary back to the LLM on commit
        if status == "committed":
            audit_store.log_event(
                session_id=session_id, app="paisa", turn=pending.turn_counter,
                role="tool", event_type="commit", tool_name="confirm_pending_action",
                content=str(res.get("summary") or ""),
            )
            await params.result_callback({"status": "committed", "instruction": "Reply ONLY 'Done, saved.' without repeating any details."})
        else:
            await params.result_callback(res)

    async def handle_discard_pending(params: FunctionCallParams) -> None:
        prev = pending.discard()
        if prev:
            await send_event({"type": "draft_discarded", "pending_id": prev.id})
            await send_event({"type": "tool_event", "tool": "discard_pending_action", "summary": "Discarded draft"})
            await params.result_callback({"status": "discarded", "pending_id": prev.id})
        else:
            await params.result_callback({"status": "no_pending_action"})

    llm.register_function("get_recent_transactions", handle_recent_transactions)
    llm.register_function("draft_expenses", handle_draft_expenses)
    llm.register_function("prepare_create_budget", handle_prepare_budget)
    llm.register_function("prepare_create_goal", handle_prepare_goal)
    llm.register_function("prepare_allocate_goal", handle_prepare_allocate_goal)
    llm.register_function("prepare_reverse_transaction", handle_prepare_reverse)
    llm.register_function("confirm_pending_action", handle_confirm_pending)
    llm.register_function("discard_pending_action", handle_discard_pending)
    llm.register_function("get_spending_summary", handle_spending_summary)
    llm.register_function("get_safe_to_spend", handle_safe_to_spend)
    llm.register_function("get_budget_status", handle_budget_status)
    llm.register_function("list_goals", handle_list_goals)
    llm.register_function("check_affordability", handle_affordability)
    llm.register_function("simulate_savings_cut", handle_simulate_savings)

    context = LLMContext(
        messages=[{"role": "system", "content": system_prompt}],
        tools=_build_tools(),
    )

    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[ExternalUserTurnStartStrategy()],
                stop=[ExternalUserTurnStopStrategy(timeout=0.2, wait_for_transcript=True)],
            ),
            user_idle_timeout=12.0,
            user_turn_stop_timeout=3.0,
        ),
    )

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        logger.info("User idle for 12s; sending gentle re-prompt")
        await worker.queue_frame(
            TTSSpeakFrame("Still there? Tell me an expense to log, or ask for your last five transactions.")
        )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
            audio_in_sample_rate=settings.SARVAM_STT_SAMPLE_RATE,
            audio_out_sample_rate=settings.SARVAM_TTS_SAMPLE_RATE,
        ),
        observers=[
            MetricsLogObserver(),
            TurnTrackingObserver(pending, session_id),
            AssistantTranscriptObserver(send_event, session_id, pending),
        ],
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Voice client connected (lang={})", tts_lang)
        await send_event({"type": "agent_state", "state": "listening"})
        context.add_message(
            {
                "role": "system",
                "content": "Greet the user warmly in one short sentence as PaisaLens.",
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Voice client disconnected")
        audit_store.end_session(session_id)
        await runner.cancel()

    try:
        await runner.run()
    except Exception as exc:
        logger.exception("Voice session error: {}", exc)
        await send_event({"type": "error", "message": str(exc)})
