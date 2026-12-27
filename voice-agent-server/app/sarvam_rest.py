from __future__ import annotations

import base64
import json
import re
from datetime import date
from typing import Any

import httpx
from loguru import logger
from pydantic import BaseModel, Field

from .config import DEFAULT_VOICES_BY_LANG, settings

VALID_CATEGORIES = [
    "Food",
    "Snacks",
    "Food Delivery",
    "Transport",
    "Groceries",
    "Shopping",
    "Utilities",
    "Subscriptions",
    "Entertainment",
    "Health",
    "Other",
    "Salary",
    "Freelance",
    "Allowance",
]


class DraftExpense(BaseModel):
    description: str
    amount_paise: int = Field(gt=0)
    category: str = "Other"
    tx_type: str = "EXPENSE"  # EXPENSE or INCOME
    payment_method: str | None = None  # CASH, UPI, BANK or None if not mentioned
    occurred_at: str = Field(default_factory=lambda: date.today().isoformat())
    confidence: str = "medium"
    notes: str = ""
    flagged_unclear: list[str] = Field(default_factory=list)


_CATEGORY_KEYWORDS: list[tuple[str, list[str]]] = [
    ("Transport", ["metro", "auto", "cab", "uber", "ola", "bus", "train", "petrol", "fuel", "rickshaw", "ride"]),
    ("Food Delivery", ["swiggy", "zomato", "delivery", "dominos", "pizza"]),
    ("Snacks", ["chai", "tea", "coffee", "snack", "samosa", "maggi", "chips", "biscuit"]),
    ("Food", ["lunch", "dinner", "breakfast", "food", "khana", "restaurant", "cafe", "meal", "thali"]),
    ("Groceries", ["grocery", "groceries", "milk", "doodh", "sabzi", "vegetable", "fruit", "dmart", "blinkit", "zepto", "instamart", "kirana"]),
    ("Shopping", ["saree", "shirt", "shoes", "clothes", "amazon", "flipkart", "myntra", "shopping", "headphone", "gift"]),
    ("Utilities", ["electricity", "bijli", "water", "wifi", "internet", "recharge", "bill", "gas", "rent"]),
    ("Subscriptions", ["netflix", "spotify", "prime", "youtube", "subscription", "icloud"]),
    ("Entertainment", ["movie", "cinema", "concert", "game", "party"]),
    ("Health", ["medicine", "doctor", "pharmacy", "hospital", "dawa", "gym"]),
    ("Salary", ["salary", "tankhwah", "stipend"]),
    ("Freelance", ["freelance", "client payment", "invoice"]),
]


def _guess_category(text: str) -> str:
    low = text.lower()
    for cat, kws in _CATEGORY_KEYWORDS:
        if any(kw in low for kw in kws):
            return cat
    return "Other"


def _guess_payment_method(text: str) -> str | None:
    low = text.lower()
    if any(w in low for w in ["upi", "gpay", "phonepe", "paytm"]):
        return "UPI"
    if any(w in low for w in ["cash", "nakad"]):
        return "CASH"
    if any(w in low for w in ["card", "bank", "netbanking", "neft"]):
        return "BANK"
    return None


def heuristic_extract_expenses(text: str) -> list[DraftExpense]:
    """Deterministic fallback parser for English/Hinglish multi-expense sentences.

    Example: "Aaj metro mein 60, lunch mein 150 aur mummy ke liye 500 ki saree li"
    -> 3 drafts totaling 71000 paise (Rs 710).
    """
    cleaned = re.sub(r"\s+(?:aur|and|plus)\s+", ", ", text.strip(), flags=re.IGNORECASE)
    # Split on commas or semicolons
    clauses = [c.strip() for c in re.split(r"[,;]+", cleaned) if c.strip()]
    drafts: list[DraftExpense] = []
    today_iso = date.today().isoformat()

    for clause in clauses:
        # Match rupee amount (e.g. ₹500, Rs 150.50, 60)
        m = re.search(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d{1,2})?)", clause, flags=re.IGNORECASE)
        if not m:
            continue
        amt_str = m.group(1)
        if "." in amt_str:
            whole, frac = amt_str.split(".", 1)
            frac = (frac + "00")[:2]
            amount_paise = int(whole) * 100 + int(frac)
        else:
            amount_paise = int(amt_str) * 100
        if amount_paise <= 0:
            continue

        cat = _guess_category(clause)
        tx_type = "INCOME" if cat in ("Salary", "Freelance", "Allowance") or "received" in clause.lower() or "earned" in clause.lower() else "EXPENSE"
        # Build a short readable description
        desc = re.sub(r"(?:₹|rs\.?|inr)?\s*\d+(?:\.\d{1,2})?", "", clause, flags=re.IGNORECASE)
        desc = re.sub(r"\b(aaj|today|mein|me|ke liye|ki|ka|ko|li|liya|spent|paid|for|on|rs|inr|rupees)\b", " ", desc, flags=re.IGNORECASE)
        desc = re.sub(r"\s+", " ", desc).strip(" .,-")
        if not desc:
            desc = cat
        else:
            desc = desc[0].upper() + desc[1:]

        drafts.append(
            DraftExpense(
                description=desc[:80],
                amount_paise=amount_paise,
                category=cat,
                tx_type=tx_type,
                payment_method=_guess_payment_method(clause),
                occurred_at=today_iso,
                confidence="medium",
                notes=clause[:160],
            )
        )
    return drafts


async def sarvam_chat(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 500,
    reasoning_effort: str | None = None,
) -> str:
    """Call Sarvam AI OpenAI-compatible chat API (/v2/chat/completions)."""
    if not settings.SARVAM_API_KEY:
        raise RuntimeError("SARVAM_API_KEY is not configured")
    payload: dict[str, Any] = {
        "model": settings.SARVAM_LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    effort = reasoning_effort if reasoning_effort is not None else settings.SARVAM_REASONING_EFFORT
    if effort:
        payload["reasoning_effort"] = effort

    url = f"{settings.SARVAM_LLM_BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.SARVAM_API_KEY}",
        "api-subscription-key": settings.SARVAM_API_KEY,
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()


async def extract_expenses_from_text(text: str) -> tuple[list[DraftExpense], str]:
    """Extract structured expense drafts from natural-language text (Hinglish/English/Indian languages).

    Returns (drafts, extractor_used) where extractor_used is 'sarvam-105b' or 'heuristic-fallback'.
    Treats LLM output as untrusted and validates every field strictly.
    """
    today_iso = date.today().isoformat()
    if settings.SARVAM_API_KEY:
        system = (
            f"Today is {today_iso}. Extract all expenses or income items from the user's message "
            "(which may be English, Hindi, Hinglish, or another Indian language). "
            "Return ONLY a JSON object: {\"drafts\": [{\"description\": string, \"amount_paise\": integer, "
            "\"category\": one of " + json.dumps(VALID_CATEGORIES) + ", "
            "\"tx_type\": \"EXPENSE\" or \"INCOME\", "
            "\"payment_method\": \"UPI\" | \"CASH\" | \"BANK\" | null (null if NOT explicitly mentioned), "
            "\"occurred_at\": \"YYYY-MM-DD\", \"confidence\": \"high\"|\"medium\"|\"low\"}]}. "
            "Never invent amounts or infer a payment method not mentioned. Multiply rupees by 100 for amount_paise."
        )
        try:
            raw = await sarvam_chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": text},
                ],
                temperature=0.0,
                max_tokens=600,
                reasoning_effort="none",
            )
            json_match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if json_match:
                parsed = json.loads(json_match.group(0))
                validated: list[DraftExpense] = []
                for item in parsed.get("drafts", []):
                    amt = item.get("amount_paise")
                    if not isinstance(amt, (int, float)) or int(amt) <= 0:
                        continue
                    cat = str(item.get("category", "Other"))
                    if cat not in VALID_CATEGORIES:
                        cat = _guess_category(str(item.get("description", "")))
                    pm = item.get("payment_method")
                    if pm not in ("UPI", "CASH", "BANK"):
                        pm = None
                    tx_type = str(item.get("tx_type", "EXPENSE")).upper()
                    if tx_type not in ("EXPENSE", "INCOME"):
                        tx_type = "EXPENSE"
                    occ = str(item.get("occurred_at", today_iso))
                    if not re.match(r"^\d{4}-\d{2}-\d{2}$", occ):
                        occ = today_iso
                    validated.append(
                        DraftExpense(
                            description=str(item.get("description", cat)).strip()[:80] or cat,
                            amount_paise=int(amt),
                            category=cat,
                            tx_type=tx_type,
                            payment_method=pm,
                            occurred_at=occ,
                            confidence=str(item.get("confidence", "high")),
                            notes=text[:160],
                        )
                    )
                if validated:
                    return validated, "sarvam-105b"
        except Exception as exc:
            logger.warning("Sarvam LLM extraction failed, falling back to heuristic: {}", exc)

    return heuristic_extract_expenses(text), "heuristic-fallback"


async def extract_receipt_image(file_bytes: bytes, filename: str, content_type: str) -> dict[str, Any]:
    """Extract bill/receipt/UPI screenshot fields via Sarvam Vision (with safe review fallback)."""
    flagged: list[str] = []
    if not file_bytes:
        return {"drafts": [], "raw_text": "", "flagged_unclear": ["empty image file"], "extractor": "none"}

    # Try Sarvam Vision / Document OCR endpoint if API key is configured.
    if settings.SARVAM_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    "https://api.sarvam.ai/doc-digitization/job/v1",
                    headers={"api-subscription-key": settings.SARVAM_API_KEY},
                    files={"file": (filename or "receipt.png", file_bytes, content_type or "image/png")},
                )
                if resp.status_code < 400:
                    data = resp.json()
                    raw_text = str(data.get("text") or data.get("output") or "")
                    if raw_text.strip():
                        drafts, extractor = await extract_expenses_from_text(raw_text)
                        return {
                            "drafts": [d.model_dump() for d in drafts],
                            "raw_text": raw_text[:1000],
                            "flagged_unclear": [] if drafts else ["amount could not be confidently read — please review or enter manually"],
                            "extractor": f"sarvam-vision+{extractor}",
                        }
        except Exception as exc:
            logger.warning("Sarvam Vision call failed (will return manual-review draft): {}", exc)

    # Return an honest review-needed response rather than fabricating receipt amounts.
    flagged.append("Could not automatically read receipt fields; please confirm merchant, total amount, and category manually.")
    return {
        "drafts": [],
        "raw_text": "",
        "filename": filename,
        "flagged_unclear": flagged,
        "extractor": "manual-review-required",
    }


async def synthesize_speech(
    text: str,
    language: str | None = None,
    voice: str | None = None,
    pace: float = 1.25,
) -> tuple[bytes, str]:
    """Synthesize speech using Sarvam Bulbul v4 Flash REST API. Returns (wav_bytes, mime_type)."""
    if not settings.SARVAM_API_KEY:
        raise RuntimeError("SARVAM_API_KEY is not configured")
    lang = language or settings.SARVAM_DEFAULT_LANGUAGE
    speaker = voice or DEFAULT_VOICES_BY_LANG.get(lang, settings.SARVAM_TTS_VOICE)
    payload = {
        "text": text[:1500],
        "target_language_code": lang,
        "speaker": speaker,
        "model": settings.SARVAM_TTS_MODEL,
        "pace": pace,
        "speech_sample_rate": settings.SARVAM_TTS_SAMPLE_RATE,
    }
    headers = {
        "api-subscription-key": settings.SARVAM_API_KEY,
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post("https://api.sarvam.ai/text-to-speech", json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        audios = data.get("audios") or []
        if not audios:
            raise RuntimeError("Sarvam TTS returned no audio")
        return base64.b64decode(audios[0]), "audio/wav"
