import pymupdf
from fastapi.testclient import TestClient

from app.main import app
from app.newspaper import MAX_NEWSPAPER_PAGES, newspaper_store
from app.suchi_agent import SUCHI_TTS_PACE, detect_utterance_language


def _make_synthetic_pdf(num_pages: int) -> bytes:
    doc = pymupdf.open()
    for i in range(1, num_pages + 1):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"Daily Chronicle Page {i}\nHeadline {i}: City Metro expands line {i} for commuters.\nDetails about transport budget and stations.",
        )
    data = doc.tobytes()
    doc.close()
    return data


def test_suchi_sample_and_endpoints():
    client = TestClient(app)

    r_news = client.get("/api/suchi/newspaper")
    assert r_news.status_code == 200
    data = r_news.json()
    assert 1 <= data["page_count"] <= MAX_NEWSPAPER_PAGES
    assert len(data["headlines"]) >= 1

    r_img = client.get("/api/suchi/pages/1/image")
    assert r_img.status_code == 200
    assert r_img.headers["content-type"].startswith("image/jpeg")
    assert len(r_img.content) > 1000

    r_txt = client.get("/api/suchi/pages/1/text")
    assert r_txt.status_code == 200
    assert len(r_txt.json()["text"]) > 100

    hits = newspaper_store.search_pages("Sam Altman")
    assert len(hits) >= 1
    assert hits[0]["page"] == 1

    coal_hits = newspaper_store.search_pages("coal mine")
    assert len(coal_hits) >= 1
    assert any(h["page"] == 3 for h in coal_hits)

    r_chat = client.post(
        "/api/suchi/chat",
        json={"message": "Tell me about Sam Altman on page 1", "session_id": "test-suchi"},
    )
    assert r_chat.status_code == 200
    chat_json = r_chat.json()
    assert len(chat_json["answer"]) > 20
    assert chat_json["navigate_page"] == 1

    # Upload 9-page PDF -> must be capped at 6 pages
    pdf_9 = _make_synthetic_pdf(9)
    r_up = client.post(
        "/api/suchi/upload",
        files={"file": ("synthetic_9p.pdf", pdf_9, "application/pdf")},
    )
    assert r_up.status_code == 200
    up_json = r_up.json()
    assert up_json["page_count"] == MAX_NEWSPAPER_PAGES

    # Reset back to TOI sample
    r_reset = client.post("/api/suchi/reset")
    assert r_reset.status_code == 200
    assert "Times of India" in r_reset.json()["title"]

    # Dynamic language detection & 1.25x pace checks
    assert SUCHI_TTS_PACE == 1.25
    assert detect_utterance_language("नमस्ते आज की खबर बताओ", None) == "hi-IN"
    assert detect_utterance_language("Hello", "en") == "en-IN"
    assert detect_utterance_language("வணக்கம்", None) == "ta-IN"
    print("All Suchi newspaper backend checks passed!")


if __name__ == "__main__":
    test_suchi_sample_and_endpoints()
