from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
_NEWSPAPER_DB_PATH = _SERVER_DIR / "data" / "newspaper.db"


class HeadlineItem(BaseModel):
    id: str
    title: str
    summary: str
    page: int
    section: str = "News"
    body: str = ""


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


class NewspaperSQLiteRepo:
    """SQLite WAL store for structured newspaper pages and heading-indexed articles."""

    def __init__(self, db_path: Path = _NEWSPAPER_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS newspapers (
                        doc_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        edition TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        page_count INTEGER NOT NULL,
                        structured INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS newspaper_pages (
                        doc_id TEXT NOT NULL,
                        page INTEGER NOT NULL,
                        raw_text TEXT NOT NULL,
                        char_count INTEGER NOT NULL,
                        PRIMARY KEY (doc_id, page)
                    );
                    CREATE TABLE IF NOT EXISTS newspaper_articles (
                        id TEXT PRIMARY KEY,
                        doc_id TEXT NOT NULL,
                        page INTEGER NOT NULL,
                        heading TEXT NOT NULL,
                        section TEXT NOT NULL DEFAULT 'News',
                        summary TEXT NOT NULL DEFAULT '',
                        body TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_articles_doc_page
                        ON newspaper_articles(doc_id, page);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def load_structured_articles(self, doc_id: str) -> list[HeadlineItem] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT structured FROM newspapers WHERE doc_id = ?", (doc_id,)
                ).fetchone()
                if not row or not row["structured"]:
                    return None
                rows = conn.execute(
                    """
                    SELECT id, page, heading, section, summary, body
                    FROM newspaper_articles
                    WHERE doc_id = ?
                    ORDER BY page ASC, id ASC
                    """,
                    (doc_id,),
                ).fetchall()
                return [
                    HeadlineItem(
                        id=r["id"],
                        title=r["heading"],
                        summary=r["summary"],
                        page=r["page"],
                        section=r["section"],
                        body=r["body"],
                    )
                    for r in rows
                ]
            finally:
                conn.close()

    def save_structured_doc(self, doc: NewspaperDoc) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO newspapers (doc_id, title, edition, filename, page_count, structured, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        title = excluded.title,
                        edition = excluded.edition,
                        filename = excluded.filename,
                        page_count = excluded.page_count,
                        structured = excluded.structured
                    """,
                    (
                        doc.doc_id,
                        doc.title,
                        doc.edition,
                        doc.filename,
                        len(doc.pages),
                        1 if doc.headlines_ready else 0,
                        now,
                    ),
                )
                conn.execute("DELETE FROM newspaper_pages WHERE doc_id = ?", (doc.doc_id,))
                for p in doc.pages:
                    conn.execute(
                        "INSERT INTO newspaper_pages (doc_id, page, raw_text, char_count) VALUES (?, ?, ?, ?)",
                        (doc.doc_id, p.page, p.text, p.char_count),
                    )
                conn.execute("DELETE FROM newspaper_articles WHERE doc_id = ?", (doc.doc_id,))
                for a in doc.headlines:
                    conn.execute(
                        """
                        INSERT INTO newspaper_articles (id, doc_id, page, heading, section, summary, body)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (a.id, doc.doc_id, a.page, a.title, a.section, a.summary, a.body),
                    )
                conn.commit()
            finally:
                conn.close()


def _clean_page_text(page: pymupdf.Page) -> str:
    """Extract clean readable text from a multi-column newspaper PDF page."""
    raw = page.get_text("text", sort=True) or ""
    raw = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", raw)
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
            snippet = p.text[idx + len(ln) : idx + len(ln) + 500].replace("\n", " ").strip()
            items.append(
                HeadlineItem(
                    id=f"h-{p.page}-{len(items)+1:02d}",
                    title=ln.rstrip(" |0123456789"),
                    summary=snippet[:200] + ("..." if len(snippet) > 200 else ""),
                    page=p.page,
                    section="Front Page" if p.page == 1 else f"Page {p.page}",
                    body=snippet,
                )
            )
            page_hits += 1
            if page_hits >= 3:
                break
    return items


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


async def _extract_articles_for_page(doc_id: str, page: PageContent) -> list[HeadlineItem]:
    """Extract EVERY news article on a single page, structured by heading, summary, and detailed body."""
    if page.char_count < 120:
        return []

    system = (
        f"You are structuring Page {page.page} of an Indian newspaper into valid JSON articles. "
        "Extract EVERY real news story on this page (including sidebars, briefs, weather/AQI boxes, and bottom stories; skip pure commercial ads and mastheads). "
        "Return ONLY valid JSON: "
        "{\"articles\": [{\"heading\": string, \"section\": string, \"summary\": string, \"body\": string}]}. "
        "Rules: "
        "1) 'heading' is the crisp story headline. "
        "2) 'summary' is 1 concise sentence. "
        "3) 'body' is 2-3 sentences covering all key facts, names, locations, and numbers (max 70 words). "
        "Escape any double quotes inside strings properly."
    )
    try:
        raw = await sarvam_chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": page.text[:13500]},
            ],
            temperature=0.0,
            max_tokens=2400,
            reasoning_effort="none",
        )
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        articles_raw: list[dict[str, Any]] = []
        if m:
            try:
                parsed = json.loads(m.group(0))
                articles_raw = parsed.get("articles", [])
            except json.JSONDecodeError:
                # Recover individual complete article JSON objects if outer array was truncated
                for obj_m in re.finditer(r"\{[^{}]*\"heading\"[^{}]*\}", m.group(0), flags=re.DOTALL):
                    try:
                        articles_raw.append(json.loads(obj_m.group(0)))
                    except Exception:
                        continue

        out: list[HeadlineItem] = []
        for idx, item in enumerate(articles_raw, start=1):
            heading = str(item.get("heading") or "").strip()
            if not heading:
                continue
            summary = str(item.get("summary") or "").strip() or heading
            body = str(item.get("body") or "").strip() or summary
            section = str(item.get("section") or f"Page {page.page}").strip()
            out.append(
                HeadlineItem(
                    id=f"{doc_id}-p{page.page}-a{idx:02d}",
                    title=heading,
                    summary=summary,
                    page=page.page,
                    section=section,
                    body=body,
                )
            )
        if out:
            return out
    except Exception as exc:
        logger.warning("Structured extraction failed for page {}: {}", page.page, exc)

    return _heuristic_headlines([page])


class NewspaperStore:
    """SQLite-backed active newspaper store (preloads TOI 6-page sample & structures per-page articles)."""

    def __init__(self) -> None:
        self._doc: NewspaperDoc | None = None
        self._lock = asyncio.Lock()
        self.repo = NewspaperSQLiteRepo()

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
            doc = self._load_default_sync()
            cached = self.repo.load_structured_articles(doc.doc_id)
            if cached:
                doc.headlines = cached
                doc.headlines_ready = True
            self._doc = doc
        return self._doc

    async def get_doc(self, ensure_headlines: bool = True) -> NewspaperDoc:
        doc = self.get_doc_sync()
        if ensure_headlines and not doc.headlines_ready:
            async with self._lock:
                if not doc.headlines_ready:
                    cached = self.repo.load_structured_articles(doc.doc_id)
                    if cached:
                        doc.headlines = cached
                        doc.headlines_ready = True
                    else:
                        await self._ingest_structured_articles(doc)
        return doc

    async def load_uploaded_pdf(self, raw_bytes: bytes, filename: str) -> NewspaperDoc:
        doc = _build_doc_from_bytes(raw_bytes, filename=filename)
        async with self._lock:
            self._doc = doc
            cached = self.repo.load_structured_articles(doc.doc_id)
            if cached:
                doc.headlines = cached
                doc.headlines_ready = True
            else:
                await self._ingest_structured_articles(doc)
        return doc

    async def reset_to_sample(self) -> NewspaperDoc:
        doc = self._load_default_sync()
        async with self._lock:
            self._doc = doc
            cached = self.repo.load_structured_articles(doc.doc_id)
            if cached:
                doc.headlines = cached
                doc.headlines_ready = True
            else:
                await self._ingest_structured_articles(doc)
        return doc

    async def _ingest_structured_articles(self, doc: NewspaperDoc) -> None:
        """Run parallel per-page structured article extraction and persist to SQLite."""
        if not settings.SARVAM_API_KEY:
            doc.headlines_ready = True
            self.repo.save_structured_doc(doc)
            return

        tasks = [_extract_articles_for_page(doc.doc_id, p) for p in doc.pages]
        per_page_results = await asyncio.gather(*tasks)
        all_articles: list[HeadlineItem] = []
        for page_items in per_page_results:
            all_articles.extend(page_items)

        if all_articles:
            doc.headlines = all_articles
            doc.headlines_ready = True
        else:
            doc.headlines_ready = True
        self.repo.save_structured_doc(doc)
        logger.info("Ingested {} structured articles into SQLite for doc {}", len(doc.headlines), doc.doc_id)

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
        """Search structured articles first (heading + summary + body), then raw page text."""
        doc = self.get_doc_sync()
        q = query.strip().lower()
        if not q:
            return []
        terms = [t for t in re.split(r"\W+", q) if len(t) >= 2]

        article_hits: list[dict[str, Any]] = []
        for a in doc.headlines:
            h_low = a.title.lower()
            s_low = a.summary.lower()
            b_low = a.body.lower()
            score = 0
            if q in h_low:
                score += 20
            if q in s_low or q in b_low:
                score += 10
            for t in terms:
                score += h_low.count(t) * 6 + s_low.count(t) * 3 + b_low.count(t) * 2
            if score > 0:
                article_hits.append(
                    {
                        "page": a.page,
                        "heading": a.title,
                        "section": a.section,
                        "summary": a.summary,
                        "body": a.body,
                        "score": score,
                        "excerpt": f"{a.title}: {a.body or a.summary}",
                    }
                )

        article_hits.sort(key=lambda m: m["score"], reverse=True)
        if article_hits:
            return article_hits[:5]

        # Fallback to full raw page text search (never misses any word on any page)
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
            start = max(0, pos - 300)
            end = min(len(p.text), pos + 900)
            matches.append(
                {
                    "page": p.page,
                    "score": score,
                    "excerpt": p.text[start:end].strip(),
                }
            )
        matches.sort(key=lambda m: m["score"], reverse=True)
        return matches[:4]

    def get_page_details(self, page_num: int) -> dict[str, Any]:
        doc = self.get_doc_sync()
        page_num = max(1, min(len(doc.pages), page_num))
        page_obj = doc.pages[page_num - 1]
        articles = [
            {
                "heading": a.title,
                "section": a.section,
                "summary": a.summary,
                "body": a.body,
            }
            for a in doc.headlines
            if a.page == page_num
        ]
        return {
            "page": page_obj.page,
            "char_count": page_obj.char_count,
            "articles": articles,
            "text": page_obj.text[:13500],
        }

    def build_compact_context(self, active_page: int | None = None) -> str:
        doc = self.get_doc_sync()
        parts = [
            f"Newspaper: {doc.title} ({doc.edition}), total pages loaded: {len(doc.pages)}.",
            "Structured Articles by Heading:",
        ]
        for h in doc.headlines:
            detail = h.body if (active_page and h.page == active_page and h.body) else h.summary
            parts.append(f"- [Page {h.page} | {h.section}] {h.title}: {detail}")
        return "\n".join(parts)


newspaper_store = NewspaperStore()
