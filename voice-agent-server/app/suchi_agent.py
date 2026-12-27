from __future__ import annotations

import asyncio
import json
import re
import uuid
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
    TTSUpdateSettingsFrame,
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
from .newspaper import newspaper_store
from .serializer import BrowserPCMSerializer

SUCHI_TTS_PACE = 1.25

_SHORT_LANG_MAP = {
    "en": "en-IN",
    "hi": "hi-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "bn": "bn-IN",
    "gu": "gu-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "pa": "pa-IN",
    "od": "od-IN",
    "or": "od-IN",
}


def detect_utterance_language(text: str, stt_lang: str | None = None) -> str | None:
    """Resolve Sarvam TTS language code from STT metadata + Unicode script fallback."""
    if stt_lang:
        cleaned = str(stt_lang).strip()
        if cleaned in DEFAULT_VOICES_BY_LANG:
            return cleaned
        short = cleaned.split("-")[0].lower()
        if short in _SHORT_LANG_MAP:
            return _SHORT_LANG_MAP[short]

    # Script fallback in case STT metadata is absent or generic
    if re.search(r"[\u0900-\u097F]", text):
        return "hi-IN"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta-IN"
    if re.search(r"[\u0C00-\u0C7F]", text):
        return "te-IN"
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn-IN"
    if re.search(r"[\u0A80-\u0AFF]", text):
        return "gu-IN"
    if re.search(r"[\u0C80-\u0CFF]", text):
        return "kn-IN"
    if re.search(r"[\u0D00-\u0D7F]", text):
        return "ml-IN"
    if re.search(r"[\u0A00-\u0A7F]", text):
        return "pa-IN"
    return None


class SuchiSTTObserver(BaseObserver):
    """Logs STT transcripts, tracks turns, and dynamically switches TTS language/voice per turn."""

    def __init__(
        self,
        session_id: str,
        initial_tts_lang: str,
        on_language_detected: Callable[[str], Awaitable[None]],
    ):
        super().__init__()
        self._session_id = session_id
        self._current_lang = initial_tts_lang
        self._on_language_detected = on_language_detected
        self.turn_counter = 0

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.source, SarvamRealtimeSTTService):
            return
        frame = data.frame
        if not isinstance(frame, TranscriptionFrame):
            return
        text = (frame.text or "").strip()
        result = frame.result or {}
        raw_lang = result.get("language") or (str(frame.language) if frame.language else None)
        detected = detect_utterance_language(text, raw_lang)

        if text:
            self.turn_counter += 1
            audit_store.log_event(
                session_id=self._session_id,
                app="suchi",
                turn=self.turn_counter,
                role="user",
                event_type="stt_final",
                content=text,
                metadata={
                    "stt_language": raw_lang,
                    "resolved_language": detected or self._current_lang,
                    "request_id": result.get("request_id"),
                },
            )
            if detected and detected != self._current_lang:
                prev_lang = self._current_lang
                self._current_lang = detected
                audit_store.log_event(
                    session_id=self._session_id,
                    app="suchi",
                    turn=self.turn_counter,
                    role="system",
                    event_type="language_switch",
                    content=f"{prev_lang} -> {detected}",
                    metadata={"from": prev_lang, "to": detected, "voice": DEFAULT_VOICES_BY_LANG.get(detected)},
                )
                await self._on_language_detected(detected)

        logger.info(
            "suchi.stt request_id={} lang={} resolved={} turn={} text={!r}",
            result.get("request_id"),
            raw_lang,
            detected,
            self.turn_counter,
            frame.text,
        )


class SuchiAssistantTranscriptObserver(BaseObserver):
    """Streams Suchi's spoken reply text chunks to the browser UI and audits final replies."""

    def __init__(
        self,
        send_event: Callable[[dict[str, Any]], Awaitable[None]],
        session_id: str,
        get_turn: Callable[[], int],
    ):
        super().__init__()
        self._send_event = send_event
        self._session_id = session_id
        self._get_turn = get_turn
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
                    app="suchi",
                    turn=self._get_turn(),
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


SUCHI_SYSTEM_PROMPT = (
    "You are Suchi, a warm, casual friend chatting over morning tea about today's newspaper. "
    "Talk naturally like a human friend — NEVER read headlines or article text word-for-word like a robotic news anchor. "
    "Never use markdown, bullet points, asterisks, or emoji. "
    "CRITICAL LANGUAGE RULE: ALWAYS reply in the EXACT same language as the user's LAST message. "
    "If the user spoke Hindi, reply in natural spoken Hindi. If Hinglish, reply in Hinglish. If English, reply in English. If Tamil, reply in Tamil. "
    "Switch language immediately whenever the user switches. "
    "BREVITY RULE: Keep every reply short — 2 to 3 crisp spoken sentences max. "
    "GROUNDING RULE: Whenever the user asks about ANY topic, incident, place, or keyword (e.g. coal mine, AQI, blast, Trump, etc.), "
    "ALWAYS call search_newspaper(query) FIRST before answering so you get the exact page and full article details — never guess which page it is on. "
    "Explain stories in your own simple, everyday words (what happened and why it matters), and call jump_to_page when switching pages."
)


def _build_suchi_tools() -> ToolsSchema:
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name="get_headlines",
                description="Get the top headlines and brief summaries from the loaded newspaper (all pages or a specific page).",
                properties={
                    "page": {"type": "integer", "description": "Optional page number (1 to 6). Omit for all top headlines."},
                },
                required=[],
            ),
            FunctionSchema(
                name="get_page_content",
                description="Read the full extracted text of a specific newspaper page (1 to 6) and display that page to the user.",
                properties={
                    "page": {"type": "integer", "description": "1-indexed page number to read."},
                },
                required=["page"],
            ),
            FunctionSchema(
                name="search_newspaper",
                description="Search across all loaded newspaper pages for a topic, person, place, or keyword.",
                properties={
                    "query": {"type": "string", "description": "Search query or keyword."},
                },
                required=["query"],
            ),
            FunctionSchema(
                name="jump_to_page",
                description="Switch the user's newspaper viewer on the left side to a specific page number.",
                properties={
                    "page": {"type": "integer", "description": "1-indexed page number to display."},
                },
                required=["page"],
            ),
        ]
    )


async def run_suchi_voice_session(websocket: WebSocket, language: str | None = None) -> None:
    """Run a real-time Pipecat + Sarvam AI voice session for Suchi newspaper reading."""
    if not settings.SARVAM_API_KEY:
        await websocket.send_text(
            json.dumps({"type": "error", "message": "SARVAM_API_KEY is missing on voice-agent-server."})
        )
        await websocket.close(code=1011)
        return

    doc = await newspaper_store.get_doc(ensure_headlines=True)
    session_id = f"suchi_voice_{uuid.uuid4().hex[:10]}"

    tts_lang = language if language and language != "auto" else "hi-IN"
    stt_lang = None if not language or language == "auto" else language
    tts_voice = DEFAULT_VOICES_BY_LANG.get(tts_lang, settings.SARVAM_TTS_VOICE)
    audit_store.start_session(session_id, app="suchi", language=tts_lang)

    async def send_event(payload: dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(payload))
        except Exception as exc:
            logger.debug("Suchi WS send_event skipped: {}", exc)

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
            pace=SUCHI_TTS_PACE,
            min_buffer_size=30,
        ),
    )

    llm = SarvamLLMService(
        api_key=settings.SARVAM_API_KEY,
        settings=SarvamLLMService.Settings(
            model=settings.SARVAM_LLM_MODEL,
            reasoning_effort=settings.SARVAM_REASONING_EFFORT,
            system_instruction=SUCHI_SYSTEM_PROMPT,
            max_tokens=220,
        ),
    )

    @stt.event_handler("on_connection_error")
    async def on_stt_connection_error(service, error):
        logger.warning("Suchi STT connection error: {}", error)
        await send_event({"type": "warning", "message": f"STT hiccup: {error}"})

    @stt.event_handler("on_usable_changed")
    async def on_stt_usable_changed(service, usable):
        if not usable:
            await send_event({"type": "error", "message": "Speech recognition disconnected. Tap mic to reconnect."})

    worker_ref: dict[str, PipelineWorker] = {}

    async def handle_language_detected(new_lang: str) -> None:
        new_voice = DEFAULT_VOICES_BY_LANG.get(new_lang, settings.SARVAM_TTS_VOICE)
        logger.info("Suchi switching TTS dynamically -> lang={} voice={} pace={}", new_lang, new_voice, SUCHI_TTS_PACE)
        w = worker_ref.get("worker")
        if w is not None:
            await w.queue_frame(
                TTSUpdateSettingsFrame(
                    delta=SarvamTTSService.Settings(
                        language=new_lang,
                        voice=new_voice,
                        pace=SUCHI_TTS_PACE,
                    )
                )
            )

    stt_observer = SuchiSTTObserver(
        session_id=session_id,
        initial_tts_lang=tts_lang,
        on_language_detected=handle_language_detected,
    )

    # --- NEWSPAPER TOOLS ---
    async def handle_get_headlines(params: FunctionCallParams) -> None:
        current = newspaper_store.get_doc_sync()
        page_filter = params.arguments.get("page")
        items = current.headlines
        if page_filter is not None:
            p_num = int(page_filter)
            items = [h for h in items if h.page == p_num]
            await send_event({"type": "navigate_page", "page": p_num})
        await send_event({"type": "tool_event", "tool": "get_headlines", "summary": f"Loaded {len(items)} headline(s)"})
        audit_store.log_event(
            session_id=session_id,
            app="suchi",
            turn=stt_observer.turn_counter,
            role="tool",
            event_type="tool_call",
            tool_name="get_headlines",
            content=f"page={page_filter}, count={len(items)}",
        )
        await params.result_callback(
            {
                "newspaper": current.title,
                "edition": current.edition,
                "page_count": len(current.pages),
                "headlines": [
                    {"page": h.page, "title": h.title, "summary": h.summary, "section": h.section}
                    for h in items
                ],
            }
        )

    async def handle_get_page_content(params: FunctionCallParams) -> None:
        current = newspaper_store.get_doc_sync()
        page_num = max(1, min(len(current.pages), int(params.arguments.get("page") or 1)))
        details = newspaper_store.get_page_details(page_num)
        await send_event({"type": "navigate_page", "page": page_num})
        await send_event({"type": "tool_event", "tool": "get_page_content", "summary": f"Reading page {page_num}"})
        audit_store.log_event(
            session_id=session_id,
            app="suchi",
            turn=stt_observer.turn_counter,
            role="tool",
            event_type="tool_call",
            tool_name="get_page_content",
            content=f"page={page_num}, articles={len(details.get('articles', []))}",
        )
        await params.result_callback(details)

    async def handle_search_newspaper(params: FunctionCallParams) -> None:
        query = str(params.arguments.get("query") or "").strip()
        matches = newspaper_store.search_pages(query)
        if matches:
            await send_event({"type": "navigate_page", "page": matches[0]["page"]})
        await send_event(
            {"type": "tool_event", "tool": "search_newspaper", "summary": f"Searched '{query}' ({len(matches)} hit(s))"}
        )
        audit_store.log_event(
            session_id=session_id,
            app="suchi",
            turn=stt_observer.turn_counter,
            role="tool",
            event_type="tool_call",
            tool_name="search_newspaper",
            content=f"query={query}, hits={len(matches)}",
        )
        await params.result_callback({"query": query, "matches": matches})

    async def handle_jump_to_page(params: FunctionCallParams) -> None:
        current = newspaper_store.get_doc_sync()
        page_num = max(1, min(len(current.pages), int(params.arguments.get("page") or 1)))
        await send_event({"type": "navigate_page", "page": page_num})
        await send_event({"type": "tool_event", "tool": "jump_to_page", "summary": f"Turned to page {page_num}"})
        audit_store.log_event(
            session_id=session_id,
            app="suchi",
            turn=stt_observer.turn_counter,
            role="tool",
            event_type="tool_call",
            tool_name="jump_to_page",
            content=f"page={page_num}",
        )
        await params.result_callback({"status": "ok", "page": page_num})

    llm.register_function("get_headlines", handle_get_headlines)
    llm.register_function("get_page_content", handle_get_page_content)
    llm.register_function("search_newspaper", handle_search_newspaper)
    llm.register_function("jump_to_page", handle_jump_to_page)

    headlines_brief = "\n".join(
        f"- [Page {h.page}] {h.title}: {h.summary}" for h in doc.headlines
    )
    context = LLMContext(
        messages=[
            {
                "role": "system",
                "content": (
                    f"{SUCHI_SYSTEM_PROMPT}\n\n"
                    f"Active newspaper: {doc.title} ({doc.edition}), {len(doc.pages)} pages.\n"
                    f"Top headlines:\n{headlines_brief}"
                ),
            }
        ],
        tools=_build_suchi_tools(),
    )

    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[ExternalUserTurnStartStrategy()],
                stop=[ExternalUserTurnStopStrategy(timeout=0.2, wait_for_transcript=True)],
            ),
            user_idle_timeout=15.0,
            user_turn_stop_timeout=3.0,
        ),
    )

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        await worker.queue_frame(
            TTSSpeakFrame("Still there? Tell me which story you want to hear about.")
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
            stt_observer,
            SuchiAssistantTranscriptObserver(send_event, session_id, lambda: stt_observer.turn_counter),
        ],
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    worker_ref["worker"] = worker

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Suchi voice client connected (lang={})", tts_lang)
        await send_event({"type": "agent_state", "state": "listening"})
        intro_lang_hint = (
            "in Hinglish/Hindi starting with 'Namaste, kya aapko pata hai'"
            if tts_lang in ("hi-IN", "auto")
            else f"in {tts_lang}"
        )
        context.add_message(
            {
                "role": "system",
                "content": (
                    f"Give a very short, warm intro {intro_lang_hint} (2 sentences max): "
                    "briefly mention 2 or 3 interesting headlines from today's paper in your own casual words "
                    "(do NOT read headline titles word-for-word), and ask which one they want to talk about."
                ),
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Suchi voice client disconnected")
        audit_store.end_session(session_id)
        await runner.cancel()

    try:
        await runner.run()
    except Exception as exc:
        logger.exception("Suchi voice session error: {}", exc)
        await send_event({"type": "error", "message": str(exc)})
