from __future__ import annotations

import base64
import re
from datetime import date
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel

from .agent import run_voice_session
from .config import settings
from .money_client import money_client
from .pending import PendingActionState
from .sarvam_rest import (
    extract_expenses_from_text,
    extract_receipt_image,
    sarvam_chat,
    synthesize_speech,
)

app = FastAPI(title="PaisaLens Voice Agent Server", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS + ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Per-session pending action store for text /api/chat double confirmation
_CHAT_PENDING: dict[str, PendingActionState] = {}


def _get_chat_pending(session_id: str) -> PendingActionState:
    if session_id not in _CHAT_PENDING:
        _CHAT_PENDING[session_id] = PendingActionState(money_client)
    return _CHAT_PENDING[session_id]


_YES_RE = re.compile(
    r"^\s*(yes|yep|yeah|ok|okay|sure|confirm|save|save it|approve|haan|ha|han|ji|kar do|save kar do|pakka|bilkul|theek hai|done|go ahead|yes confirm|yes save)\b",
    re.IGNORECASE,
)
_NO_RE = re.compile(
    r"^\s*(no|nope|cancel|discard|stop|mat karo|mat save|nahi|rehne do|drop|delete)\b",
    re.IGNORECASE,
)


class ChatRequest(BaseModel):
    message: str
    language: str | None = None
    include_audio: bool = False
    session_id: str = "default"


class ExtractTextRequest(BaseModel):
    text: str


class TTSRequest(BaseModel):
    text: str
    language: str | None = None
    voice: str | None = None


class ConfirmDraftsRequest(BaseModel):
    drafts: list[dict[str, Any]]
    session_id: str | None = None
    pending_id: str | None = None


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "voice-agent-server",
        "sarvam_configured": bool(settings.SARVAM_API_KEY),
        "money_api_url": settings.MONEY_API_URL,
        "stt_model": settings.SARVAM_STT_MODEL,
        "tts_model": settings.SARVAM_TTS_MODEL,
        "llm_model": settings.SARVAM_LLM_MODEL,
    }


@app.websocket("/ws/voice")
async def ws_voice(websocket: WebSocket, language: str = Query(default="auto")) -> None:
    await websocket.accept()
    try:
        await run_voice_session(websocket, language=language)
    except WebSocketDisconnect:
        logger.info("WebSocket /ws/voice disconnected")
    except Exception as exc:
        logger.exception("WebSocket /ws/voice failed: {}", exc)


@app.post("/api/extract/text")
async def api_extract_text(req: ExtractTextRequest) -> dict[str, Any]:
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")
    drafts, extractor = await extract_expenses_from_text(req.text)
    total_paise = sum(d.amount_paise for d in drafts)
    return {
        "drafts": [d.model_dump() for d in drafts],
        "total_paise": total_paise,
        "extractor": extractor,
    }


@app.post("/api/extract/receipt")
async def api_extract_receipt(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    return await extract_receipt_image(content, file.filename or "receipt.png", file.content_type or "image/png")


@app.post("/api/drafts/confirm")
async def api_confirm_drafts(req: ConfirmDraftsRequest) -> dict[str, Any]:
    """Commit explicitly UI-approved draft expenses into money-backend in integer paise."""
    if not req.drafts:
        raise HTTPException(status_code=400, detail="no drafts provided")
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for d in req.drafts:
        amount_paise = int(d.get("amount_paise") or 0)
        if amount_paise <= 0:
            errors.append({"draft": d, "error": "amount_paise must be positive"})
            continue
        acc_id = await money_client.resolve_account_id(d.get("payment_method"))
        cat_id = await money_client.resolve_category_id(d.get("category", "Other"))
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
        res = await money_client.create_transaction(payload)
        if "error" in res:
            errors.append({"draft": d, "error": res["error"]})
        else:
            results.append(res)

    # Clear matching pending chat action so text/voice stays synced with UI button click
    if req.session_id and req.session_id in _CHAT_PENDING:
        state = _CHAT_PENDING[req.session_id]
        if state.current and (not req.pending_id or state.current.id == req.pending_id):
            state.discard()

    return {"saved": results, "errors": errors, "saved_count": len(results)}


@app.post("/api/chat")
async def api_chat(req: ChatRequest) -> dict[str, Any]:
    """Grounded text chat supporting recent transactions Q&A, affordability, and DOUBLE-confirmed writes."""
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="message is required")
    low = msg.lower()
    pending = _get_chat_pending(req.session_id)
    pending.next_turn()

    drafts: list[dict[str, Any]] = []
    pending_id: str | None = None
    confirmation_stage: str | None = None
    saved_pending_id: str | None = None
    discarded_pending_id: str | None = None
    affordability: dict[str, Any] | None = None
    answer = ""

    # 0. Check if user is confirming or discarding a pending draft!
    if pending.current and _NO_RE.match(msg):
        prev = pending.discard()
        discarded_pending_id = prev.id if prev else None
        answer = "Okay, discarded that draft — nothing was saved."

    elif pending.current and _YES_RE.match(msg):
        res = await pending.advance_confirmation(force_ui_approve=False)
        status = res.get("status")
        if status == "requires_second_confirmation":
            pending_id = res.get("pending_id")
            confirmation_stage = "confirm_2"
            answer = f"Just to double-confirm (2/2): {res.get('summary')}. Say yes again to save it to your ledger."
        elif status == "committed":
            saved_pending_id = res.get("pending_id")
            confirmation_stage = "committed"
            answer = f"Done! Saved to your ledger: {res.get('summary')}."
        else:
            answer = f"Could not save right now: {res.get('result') or res.get('message')}"

    # Fetch live grounded context including RECENT TRANSACTIONS!
    today_iso = date.today().isoformat()
    month_start = date.today().replace(day=1).isoformat()
    month_period = date.today().strftime("%Y-%m")
    try:
        recent_res = await money_client.search_transactions(limit=10)
        recent_txs = recent_res.get("transactions") or []
        daily = await money_client.get_daily_summary(today_iso)
        monthly = await money_client.get_period_summary(month_start, today_iso)
        budgets = await money_client.get_budget_status(month_period)
        safe = await money_client.get_safe_to_spend()
        goals_list = await money_client.list_goals()
    except Exception as exc:
        logger.warning("money-backend unreachable during /api/chat: {}", exc)
        recent_txs, daily, monthly, budgets, safe, goals_list = [], {}, {}, {}, {}, []

    # 1. Detect affordability question
    if not answer:
        aff_match = re.search(
            r"(?:can i afford|afford|le sakta|le sakti|kharid).*?(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d{1,2})?)",
            low,
        )
        if aff_match:
            rupees = float(aff_match.group(1))
            item = re.sub(r".*(?:₹|rs\.?|inr)?\s*\d+(?:\.\d{1,2})?", "", msg).strip(" ?.") or "purchase"
            affordability = await money_client.check_affordability(item, max(1, int(round(rupees * 100))))
            answer = affordability.get("explanation", "I checked your safe-to-spend balance.")

    # 2. Detect explicit recent-transactions request (never mistake "last 5 transactions" for an expense!)
    is_recent_query = any(
        k in low for k in ["last transaction", "last 5", "last five", "recent transaction", "pichhl", "latest transaction", "history", "transactions"]
    )

    # 3. Detect spending-log sentence (has digits, not a question, not recent-transactions query)
    if not answer and not is_recent_query and re.search(r"\d", msg) and not msg.endswith("?") and not any(
        w in low for w in ["how much", "kitna", "kitne", "kahan", "where", "budget", "safe to spend", "save"]
    ):
        extracted, extractor = await extract_expenses_from_text(msg)
        if extracted:
            drafts = [d.model_dump() for d in extracted]
            total_rs = sum(d.amount_paise for d in extracted) / 100
            summary = ", ".join(
                f"{d.description} ₹{d.amount_paise / 100:g} ({d.category})" for d in extracted
            ) + f" — total ₹{total_rs:g}"
            action = pending.stage(kind="transactions", summary=summary, payload={}, drafts=drafts)
            pending_id = action.id
            confirmation_stage = "confirm_1"
            answer = (
                f"Prepared {len(extracted)} draft entr{'y' if len(extracted) == 1 else 'ies'} ({extractor}): "
                f"{summary}. Confirm once to proceed (or tap Approve)."
            )

    # 4. Grounded Q&A via Sarvam 105B with REAL recent transactions included!
    if not answer:
        compact_recent = [
            {
                "id": t.get("id"),
                "description": t.get("counterparty") or t.get("note") or t.get("tx_type"),
                "amount_rupees": (t.get("total_amount_paise") or 0) / 100,
                "category": t.get("category_name") or "Other",
                "account": t.get("account_name") or "",
                "type": t.get("tx_type"),
                "date": str(t.get("occurred_at", ""))[:10],
                "is_reversed": bool(t.get("is_reversed")),
            }
            for t in recent_txs
        ]
        context_blob = {
            "today": today_iso,
            "recent_transactions": compact_recent,
            "daily_summary": daily,
            "monthly_summary": monthly,
            "budget_status": budgets,
            "safe_to_spend": safe,
            "goals": goals_list,
        }
        if settings.SARVAM_API_KEY:
            try:
                system = (
                    "You are PaisaLens, a helpful multilingual personal finance assistant for India. "
                    "Answer strictly using ONLY the JSON ledger context provided (which includes recent_transactions). "
                    "All *_paise fields are integer paise (divide by 100 for INR rupees). "
                    "If the user asks for recent or last transactions, list them directly from recent_transactions with description, rupee amount, category, and date. "
                    "Respond in plain natural language (never output raw JSON). "
                    "If data is missing, state honestly what is missing. Reply in the same language as the user."
                )
                answer = await sarvam_chat(
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": f"Context:\n{context_blob}\n\nQuestion: {msg}"},
                    ],
                    temperature=0.2,
                    max_tokens=400,
                    reasoning_effort="none",
                )
            except Exception as exc:
                logger.warning("Sarvam chat fallback: {}", exc)

        if not answer:
            if is_recent_query:
                if compact_recent:
                    lines = [
                        f"- {t['description']}: ₹{t['amount_rupees']:g} ({t['category']}, {t['date']})"
                        for t in compact_recent[:5]
                    ]
                    answer = "Your latest transactions:\n" + "\n".join(lines)
                else:
                    answer = "No transactions recorded yet."
            else:
                spent_rs = (monthly.get("total_spent_paise", 0) or 0) / 100
                safe_rs = (safe.get("safe_to_spend_paise", 0) or 0) / 100
                answer = f"This month you have spent ₹{spent_rs:,.0f}. Safe-to-spend: ₹{safe_rs:,.0f}."

    audio_b64: str | None = None
    if req.include_audio and settings.SARVAM_API_KEY and answer:
        try:
            wav_bytes, _ = await synthesize_speech(answer, language=req.language)
            audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        except Exception as exc:
            logger.warning("Optional TTS failed: {}", exc)

    return {
        "answer": answer,
        "drafts": drafts,
        "pending_id": pending_id,
        "confirmation_stage": confirmation_stage,
        "saved_pending_id": saved_pending_id,
        "discarded_pending_id": discarded_pending_id,
        "affordability": affordability,
        "audio_wav_base64": audio_b64,
        "context_summary": {
            "month_spent_paise": monthly.get("total_spent_paise", 0),
            "safe_to_spend_paise": safe.get("safe_to_spend_paise", 0),
            "recent_count": len(recent_txs),
        },
    }


@app.post("/api/tts")
async def api_tts(req: TTSRequest) -> Response:
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")
    try:
        wav, mime = await synthesize_speech(req.text, language=req.language, voice=req.voice)
        return Response(content=wav, media_type=mime)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
