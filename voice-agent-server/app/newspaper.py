from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from loguru import logger
from pydantic import BaseModel

from .config import settings
from .sarvam_rest import sarvam_chat

MAX_NEWSPAPER_PAGES = 6

_SERVER_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_SAMPLE_PATH = _SERVER_DIR / "data" / "toi_sample_6p.pdf"
_ROOT_FALLBACK_PDF = _SERVER_DIR.parent / "Times of India_TOIDelhiBS-Delhi_20261226.pdf"


class HeadlineItem(BaseModel):
    id: str
    title: str
    summary: str
    page: int
    section: str = "News"


class PageContent(BaseModel):
    page: int
    text: str
    char_count: int
    preview: str


@dataclass
class NewspaperDoc:
    doc_id: str
    title: str
    edition: str
    filename: str
    pdf_bytes: bytes
    pages: list[PageContent]
    headlines: list[HeadlineItem] = field(default_factory=list)
    headlines_ready: bool = False
    image_cache: dict[int, bytes] = field(default_factory=dict)


def _clean_page_text(page: pymupdf.Page) -> str:
    """Extract clean readable text from a multi-column newspaper PDF page."""
    raw = page.get_text("text", sort=True) or ""
    # Rejoin hyphenated line-breaks common in narrow newspaper columns
    raw = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", raw)
    # Collapse excessive blank lines
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln)
    return cleaned.strip()


def _heuristic_headlines(pages: list[PageContent]) -> list[HeadlineItem]:
    """Deterministic fallback headline extractor from page text."""
    noise_prefixes = (
        "BENNETT, COLEMAN",
        "THE TIMES OF INDIA",
        "SATURDAY,",
        "SUNDAY,",
        "MONDAY,",
        "TUESDAY,",
        "WEDNESDAY,",
        "THURSDAY,",
        "FRIDAY,",
        "INCLUSIVE OF",
        "INVITATION PRICE",
        "PAGES ",
        "TIMES NATION",
        "TIMES CITY",
        "MOONRISE",
        "MOONSET",
        "FORECAST",
        "MAXIMUM",
        "MINIMUM",
    )
    items: list[HeadlineItem] = []
    seen: set[str] = set()
    for p in pages:
        if p.char_count < 120:
            continue
        lines = [ln.strip() for ln in p.text.splitlines() if 24 <= len(ln.strip()) <= 140]
        # Prefer lines early in the page that don't look like mastheads or bylines
        page_hits = 0
        for ln in lines:
            up = ln.upper()
            if any(up.startswith(np) for np in noise_prefixes):
                continue
            if "TNN" in ln or "@timesofindia.com" in ln:
                continue
            if ln.endswith(":") or len(ln.split()) < 4:
                continue
            key = re.sub(r"\W+", "", up)[:40]
            if key in seen:
                continue
            seen.add(key)
            idx = p.text.find(ln)
            snippet = p.text[idx + len(ln) : idx + len(ln) + 220].replace("\n", " ").strip()
            items.append(
                HeadlineItem(
                    id=f"h-{p.page}-{len(items)+1}",
                    title=ln.rstrip(" |0123456789"),
                    summary=snippet[:180] + ("..." if len(snippet) > 180 else ""),
                    page=p.page,
                    section="Front Page" if p.page == 1 else f"Page {p.page}",
                )
            )
            page_hits += 1
            if page_hits >= 2:
                break
    return items[:10]


def _build_doc_from_bytes(
    raw_pdf_bytes: bytes,
    filename: str,
    title: str | None = None,
    edition: str | None = None,
    max_pages: int = MAX_NEWSPAPER_PAGES,
) -> NewspaperDoc:
    src = pymupdf.open(stream=raw_pdf_bytes, filetype="pdf")
    total_src_pages = len(src)
    keep_count = min(max_pages, total_src_pages)
    if keep_count <= 0:
        raise ValueError("PDF contains no pages")

    if total_src_pages > max_pages:
        sliced = pymupdf.open()
        sliced.insert_pdf(src, from_page=0, to_page=keep_count - 1)
        pdf_bytes = sliced.tobytes(garbage=4, deflate=True)
        sliced.close()
    else:
        pdf_bytes = raw_pdf_bytes
    src.close()

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pages: list[PageContent] = []
    for i in range(len(doc)):
        text = _clean_page_text(doc[i])
        preview = text[:280].replace("\n", " ").strip()
        pages.append(
            PageContent(
                page=i + 1,
                text=text,
                char_count=len(text),
                preview=preview,
            )
        )
    doc.close()

    doc_id = hashlib.sha1(pdf_bytes[:65536]).hexdigest()[:12]
    inferred_title = title or Path(filename).stem.replace("_", " ")
    inferred_edition = edition or f"First {keep_count} page{'s' if keep_count != 1 else ''}"
    return NewspaperDoc(
        doc_id=doc_id,
        title=inferred_title,
        edition=inferred_edition,
        filename=filename,
        pdf_bytes=pdf_bytes,
        pages=pages,
        headlines=_heuristic_headlines(pages),
        headlines_ready=False,
    )


class NewspaperStore:
    """In-memory active newspaper document store (preloads TOI 6-page sample)."""

    def __init__(self) -> None:
        self._doc: NewspaperDoc | None = None
        self._lock = asyncio.Lock()

    def _load_default_sync(self) -> NewspaperDoc:
        if _DEFAULT_SAMPLE_PATH.exists():
            raw = _DEFAULT_SAMPLE_PATH.read_bytes()
            return _build_doc_from_bytes(
                raw,
                filename="Times_of_India_Delhi_Sample.pdf",
                title="The Times of India",
                edition="New Delhi · Dec 26, 2026",
            )
        if _ROOT_FALLBACK_PDF.exists():
            raw = _ROOT_FALLBACK_PDF.read_bytes()
            return _build_doc_from_bytes(
                raw,
                filename=_ROOT_FALLBACK_PDF.name,
                title="The Times of India",
                edition="New Delhi · Dec 26, 2026",
            )
        raise FileNotFoundError("No default newspaper sample PDF found.")

    def get_doc_sync(self) -> NewspaperDoc:
        if self._doc is None:
            self._doc = self._load_default_sync()
        return self._doc

    async def get_doc(self, ensure_headlines: bool = True) -> NewspaperDoc:
        doc = self.get_doc_sync()
        if ensure_headlines and not doc.headlines_ready:
            async with self._lock:
                if not doc.headlines_ready:
                    await self._enrich_headlines(doc)
        return doc

    async def load_uploaded_pdf(self, raw_bytes: bytes, filename: str) -> NewspaperDoc:
        doc = _build_doc_from_bytes(raw_bytes, filename=filename)
        async with self._lock:
            self._doc = doc
            await self._enrich_headlines(doc)
        return doc

    async def reset_to_sample(self) -> NewspaperDoc:
        doc = self._load_default_sync()
        async with self._lock:
            self._doc = doc
            await self._enrich_headlines(doc)
        return doc

    async def _enrich_headlines(self, doc: NewspaperDoc) -> None:
        """Use Sarvam 105B once per loaded PDF to extract clean top headlines + summaries."""
        if not settings.SARVAM_API_KEY:
            doc.headlines_ready = True
            return

        # Build compact per-page excerpts (pages with meaningful text)
        excerpts = []
        for p in doc.pages:
            if p.char_count < 100:
                continue
            excerpts.append(f"--- PAGE {p.page} ---\n{p.text[:2600]}")

        if not excerpts:
            doc.headlines_ready = True
            return

        system = (
            "You extract the top news headlines from a multi-page newspaper PDF text. "
            "Return ONLY valid JSON: {\"headlines\": [{\"title\": string, \"summary\": string, \"page\": integer, \"section\": string}]}. "
            "Include 6 to 8 major real news stories across the provided pages (skip ads, mastheads, weather boxes unless major news). "
            "Keep each title crisp (under 14 words) and each summary 1 concise sentence (under 25 words) grounded strictly in the text."
        )
        try:
            raw = await sarvam_chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": "\n\n".join(excerpts)[:12000]},
                ],
                temperature=0.1,
                max_tokens=900,
                reasoning_effort="none",
            )
            m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                extracted: list[HeadlineItem] = []
                for idx, item in enumerate(parsed.get("headlines", []), start=1):
                    title = str(item.get("title") or "").strip()
                    summary = str(item.get("summary") or "").strip()
                    page_num = int(item.get("page") or 1)
                    if not title or page_num < 1 or page_num > len(doc.pages):
                        continue
                    extracted.append(
                        HeadlineItem(
                            id=f"{doc.doc_id}-h{idx}",
                            title=title,
                            summary=summary or title,
                            page=page_num,
                            section=str(item.get("section") or f"Page {page_num}").strip(),
                        )
                    )
                if extracted:
                    doc.headlines = extracted
        except Exception as exc:
            logger.warning("Sarvam headline extraction fallback: {}", exc)
        finally:
            doc.headlines_ready = True

    def render_page_image(self, page_num: int, zoom: float = 1.6) -> bytes:
        doc = self.get_doc_sync()
        if page_num < 1 or page_num > len(doc.pages):
            raise IndexError(f"Page {page_num} out of range (1..{len(doc.pages)})")
        if page_num in doc.image_cache:
            return doc.image_cache[page_num]
        pdf = pymupdf.open(stream=doc.pdf_bytes, filetype="pdf")
        try:
            pix = pdf[page_num - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            img_bytes = pix.tobytes("jpeg", jpg_quality=86)
            doc.image_cache[page_num] = img_bytes
            return img_bytes
        finally:
            pdf.close()

    def search_pages(self, query: str) -> list[dict[str, Any]]:
        doc = self.get_doc_sync()
        q = query.strip().lower()
        if not q:
            return []
        terms = [t for t in re.split(r"\s+", q) if len(t) >= 2]
        matches: list[dict[str, Any]] = []
        for p in doc.pages:
            low = p.text.lower()
            score = low.count(q) * 5 + sum(low.count(t) for t in terms)
            if score <= 0:
                continue
            pos = low.find(q)
            if pos < 0 and terms:
                for t in terms:
                    pos = low.find(t)
                    if pos >= 0:
                        break
            start = max(0, pos - 220)
            end = min(len(p.text), pos + 700)
            matches.append(
                {
                    "page": p.page,
                    "score": score,
                    "excerpt": p.text[start:end].strip(),
                }
            )
        matches.sort(key=lambda m: m["score"], reverse=True)
        return matches[:4]

    def build_compact_context(self, active_page: int | None = None) -> str:
        doc = self.get_doc_sync()
        parts = [
            f"Newspaper: {doc.title} ({doc.edition}), total pages loaded: {len(doc.pages)}.",
            "Headlines:",
        ]
        for h in doc.headlines:
            parts.append(f"- [Page {h.page} | {h.section}] {h.title}: {h.summary}")
        parts.append("\nPage Texts:")
        for p in doc.pages:
            if p.char_count < 80:
                parts.append(f"=== PAGE {p.page} ===\n(Full-page visual / advertisement, minimal text)")
                continue
            limit = 3200 if (active_page and p.page == active_page) else 2000
            parts.append(f"=== PAGE {p.page} ===\n{p.text[:limit]}")
        return "\n".join(parts)


newspaper_store = NewspaperStore()
