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
from .audit_store import audit_store
from .newspaper import newspaper_store
from .pending import PendingActionState
from .sarvam_rest import (
    extract_expenses_from_text,
    extract_receipt_image,
    sarvam_chat,
    synthesize_speech,
)
from .suchi_agent import run_suchi_voice_session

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
# Per-session chat history for Suchi newspaper Q&A
_SUCHI_CHAT_HISTORY: dict[str, list[dict[str, str]]] = {}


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


class SuchiChatRequest(BaseModel):
    message: str
    language: str | None = None
    include_audio: bool = False
    session_id: str = "suchi-default"
    active_page: int | None = None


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
        if status == "committed":
            saved_pending_id = res.get("pending_id")
            confirmation_stage = "committed"
            answer = "Done! Saved to your ledger."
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
                f"{summary}. Confirm to save (or tap Approve)."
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

    audit_store.log_event(
        session_id=req.session_id, app="paisa", role="user",
        event_type="chat_user", content=msg,
    )
    audit_store.log_event(
        session_id=req.session_id, app="paisa", role="assistant",
        event_type="chat_assistant", content=answer,
        metadata={"confirmation_stage": confirmation_stage, "pending_id": pending_id},
    )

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


@app.get("/api/audit/conversations")
async def api_list_audit_conversations(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    return {"sessions": audit_store.list_sessions(limit=limit)}


@app.get("/api/audit/conversations/{session_id}")
async def api_get_audit_conversation(session_id: str, limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
    return {"session_id": session_id, "events": audit_store.get_session_events(session_id, limit=limit)}


@app.post("/api/tts")
async def api_tts(req: TTSRequest) -> Response:
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")
    try:
        wav, mime = await synthesize_speech(req.text, language=req.language, voice=req.voice)
        return Response(content=wav, media_type=mime)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ---------------------------------------------------------------------------
# Suchi — Newspaper Voice & Chat Endpoints
# ---------------------------------------------------------------------------


def _serialize_newspaper_overview(doc: Any) -> dict[str, Any]:
    return {
        "doc_id": doc.doc_id,
        "title": doc.title,
        "edition": doc.edition,
        "filename": doc.filename,
        "page_count": len(doc.pages),
        "headlines": [h.model_dump() for h in doc.headlines],
        "pages": [
            {
                "page": p.page,
                "char_count": p.char_count,
                "preview": p.preview,
            }
            for p in doc.pages
        ],
    }


@app.websocket("/ws/suchi")
async def ws_suchi(websocket: WebSocket, language: str = Query(default="auto")) -> None:
    await websocket.accept()
    try:
        await run_suchi_voice_session(websocket, language=language)
    except WebSocketDisconnect:
        logger.info("WebSocket /ws/suchi disconnected")
    except Exception as exc:
        logger.exception("WebSocket /ws/suchi failed: {}", exc)


@app.get("/api/suchi/newspaper")
async def api_suchi_newspaper() -> dict[str, Any]:
    try:
        doc = await newspaper_store.get_doc(ensure_headlines=True)
        return _serialize_newspaper_overview(doc)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/suchi/pages/{page_num}/image")
async def api_suchi_page_image(page_num: int) -> Response:
    try:
        img = newspaper_store.render_page_image(page_num)
        return Response(
            content=img,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )
    except IndexError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/suchi/pages/{page_num}/text")
async def api_suchi_page_text(page_num: int) -> dict[str, Any]:
    doc = newspaper_store.get_doc_sync()
    if page_num < 1 or page_num > len(doc.pages):
        raise HTTPException(status_code=404, detail=f"Page {page_num} not found")
    p = doc.pages[page_num - 1]
    return p.model_dump()


@app.get("/api/suchi/pdf")
async def api_suchi_pdf() -> Response:
    doc = newspaper_store.get_doc_sync()
    return Response(
        content=doc.pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{doc.filename}"'},
    )


@app.post("/api/suchi/upload")
async def api_suchi_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a PDF file")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded PDF is empty")
    try:
        doc = await newspaper_store.load_uploaded_pdf(content, file.filename)
        _SUCHI_CHAT_HISTORY.clear()
        return _serialize_newspaper_overview(doc)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse PDF: {exc}")


@app.post("/api/suchi/reset")
async def api_suchi_reset() -> dict[str, Any]:
    doc = await newspaper_store.reset_to_sample()
    _SUCHI_CHAT_HISTORY.clear()
    return _serialize_newspaper_overview(doc)


@app.post("/api/suchi/chat")
async def api_suchi_chat(req: SuchiChatRequest) -> dict[str, Any]:
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="message is required")

    doc = await newspaper_store.get_doc(ensure_headlines=True)
    history = _SUCHI_CHAT_HISTORY.setdefault(req.session_id, [])

    # Detect explicit page reference or search match for viewer synchronization
    navigate_page: int | None = None
    page_match = re.search(r"\bpage\s*(?:no\.?|number)?\s*(\d+)\b", msg, flags=re.IGNORECASE)
    if page_match:
        cand = int(page_match.group(1))
        if 1 <= cand <= len(doc.pages):
            navigate_page = cand

    search_hits = newspaper_store.search_pages(msg)
    if navigate_page is None and search_hits:
        navigate_page = search_hits[0]["page"]

    context_text = newspaper_store.build_compact_context(active_page=navigate_page or req.active_page)
    answer = ""

    if settings.SARVAM_API_KEY:
        try:
            system = (
                "You are Suchi, a helpful, warm multilingual newspaper reading assistant. "
                "Answer strictly using ONLY the provided newspaper headlines and page texts. "
                "When asked what news to start with or for headlines, suggest 3-4 major headlines with their page numbers "
                "and ask whether the user would like a description of any of them. "
                "When asked for a description or summary of a story, give a clear, engaging summary grounded in the article, "
                "mentioning key names, places, and facts from the paper, and offer to read more or move to another story. "
                "Reply in the same language as the user (English, Hinglish, Hindi, Tamil, etc.). "
                "Use plain conversational text without markdown bolding (**), asterisks, or raw JSON."
            )
            messages: list[dict[str, str]] = [
                {"role": "system", "content": f"{system}\n\n{context_text}"},
                *history[-8:],
                {
                    "role": "user",
                    "content": (
                        f"[User is currently viewing Page {req.active_page or 1}]\n{msg}"
                    ),
                },
            ]
            answer = await sarvam_chat(
                messages,
                temperature=0.25,
                max_tokens=520,
                reasoning_effort="none",
            )
        except Exception as exc:
            logger.warning("Suchi Sarvam chat fallback: {}", exc)

    if not answer:
        if search_hits:
            hit = search_hits[0]
            answer = f"On Page {hit['page']}, here is what the newspaper reports: {hit['excerpt'][:380]}..."
        else:
            top = "\n".join(
                f"- (Page {h.page}) {h.title}: {h.summary}" for h in doc.headlines[:4]
            )
            answer = (
                f"Here are today's top headlines from {doc.title}:\n{top}\n\n"
                "Which one would you like a full description of?"
            )

    # Also infer navigate_page from answer if Sarvam explicitly cites a page
    if navigate_page is None:
        ans_page = re.search(r"\bPage\s*(\d+)\b", answer, flags=re.IGNORECASE)
        if ans_page:
            cand = int(ans_page.group(1))
            if 1 <= cand <= len(doc.pages):
                navigate_page = cand

    history.append({"role": "user", "content": msg})
    history.append({"role": "assistant", "content": answer})
    if len(history) > 16:
        _SUCHI_CHAT_HISTORY[req.session_id] = history[-16:]

    audio_b64: str | None = None
    if req.include_audio and settings.SARVAM_API_KEY and answer:
        try:
            wav_bytes, _ = await synthesize_speech(answer, language=req.language)
            audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        except Exception as exc:
            logger.warning("Suchi optional TTS failed: {}", exc)

    audit_store.log_event(
        session_id=req.session_id, app="suchi", role="user",
        event_type="chat_user", content=msg,
    )
    audit_store.log_event(
        session_id=req.session_id, app="suchi", role="assistant",
        event_type="chat_assistant", content=answer,
        metadata={"navigate_page": navigate_page, "doc_id": doc.doc_id},
    )

    return {
        "answer": answer,
        "navigate_page": navigate_page,
        "doc_id": doc.doc_id,
        "headlines": [h.model_dump() for h in doc.headlines],
        "audio_wav_base64": audio_b64,
    }
