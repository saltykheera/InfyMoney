from __future__ import annotations

import json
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


class SuchiSTTObserver(BaseObserver):
    """Logs STT transcripts for Suchi newspaper voice sessions."""

    def __init__(self, session_id: str):
        super().__init__()
        self._session_id = session_id

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.source, SarvamRealtimeSTTService):
            return
        frame = data.frame
        if not isinstance(frame, TranscriptionFrame):
            return
        text = (frame.text or "").strip()
        if text:
            audit_store.log_event(
                session_id=self._session_id,
                app="suchi",
                role="user",
                event_type="stt_final",
                content=text,
            )
        result = frame.result or {}
        logger.info(
            "suchi.stt request_id={} lang={} text={!r}",
            result.get("request_id"),
            result.get("language"),
            frame.text,
        )


class SuchiAssistantTranscriptObserver(BaseObserver):
    """Streams Suchi's spoken reply text chunks to the browser UI over the WebSocket."""

    def __init__(self, send_event: Callable[[dict[str, Any]], Awaitable[None]], session_id: str):
        super().__init__()
        self._send_event = send_event
        self._session_id = session_id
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
    "You are Suchi, a warm, intelligent, multilingual voice companion that helps the user read today's newspaper. "
    "Respond in natural spoken language. Never use markdown, bullet points, asterisks, or emoji. "
    "Speak clearly in the same language the user uses (English, Hinglish, Hindi, Tamil, etc.). "
    "ALWAYS ground every answer strictly in the loaded newspaper pages using your tools — NEVER invent news stories, names, or statistics. "
    "When the user picks a headline, asks for a description, asks what is on a page, or asks about a topic: "
    "1) Call get_page_content or search_newspaper to read the exact reporting, and call jump_to_page so the user sees that page on screen. "
    "2) Give a clear, engaging spoken summary (2 to 4 crisp sentences unless the user asks for full details or a longer read-aloud), "
    "then offer to explain more details or move to another headline. "
    "Keep responses conversational and easy to listen to."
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
    audit_store.start_session(session_id, app="suchi", language=language or settings.SARVAM_DEFAULT_LANGUAGE)

    tts_lang = language if language and language != "auto" else settings.SARVAM_DEFAULT_LANGUAGE
    stt_lang = None if not language or language == "auto" else language
    tts_voice = DEFAULT_VOICES_BY_LANG.get(tts_lang, settings.SARVAM_TTS_VOICE)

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
            pace=1.0,
            min_buffer_size=30,
        ),
    )

    llm = SarvamLLMService(
        api_key=settings.SARVAM_API_KEY,
        settings=SarvamLLMService.Settings(
            model=settings.SARVAM_LLM_MODEL,
            reasoning_effort=settings.SARVAM_REASONING_EFFORT,
            system_instruction=SUCHI_SYSTEM_PROMPT,
            max_tokens=420,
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
        await params.result_callback(
            {
                "newspaper": current.title,
                "edition": current.edition,
                "page_count": len(current.pages),
                "headlines": [h.model_dump() for h in items],
            }
        )

    async def handle_get_page_content(params: FunctionCallParams) -> None:
        current = newspaper_store.get_doc_sync()
        page_num = max(1, min(len(current.pages), int(params.arguments.get("page") or 1)))
        page_obj = current.pages[page_num - 1]
        await send_event({"type": "navigate_page", "page": page_num})
        await send_event({"type": "tool_event", "tool": "get_page_content", "summary": f"Reading page {page_num}"})
        await params.result_callback(
            {
                "page": page_obj.page,
                "char_count": page_obj.char_count,
                "text": page_obj.text[:6500],
            }
        )

    async def handle_search_newspaper(params: FunctionCallParams) -> None:
        query = str(params.arguments.get("query") or "").strip()
        matches = newspaper_store.search_pages(query)
        if matches:
            await send_event({"type": "navigate_page", "page": matches[0]["page"]})
        await send_event(
            {"type": "tool_event", "tool": "search_newspaper", "summary": f"Searched '{query}' ({len(matches)} hit(s))"}
        )
        await params.result_callback({"query": query, "matches": matches})

    async def handle_jump_to_page(params: FunctionCallParams) -> None:
        current = newspaper_store.get_doc_sync()
        page_num = max(1, min(len(current.pages), int(params.arguments.get("page") or 1)))
        await send_event({"type": "navigate_page", "page": page_num})
        await send_event({"type": "tool_event", "tool": "jump_to_page", "summary": f"Turned to page {page_num}"})
        await params.result_callback({"status": "ok", "page": page_num})

    llm.register_function("get_headlines", handle_get_headlines)
    llm.register_function("get_page_content", handle_get_page_content)
    llm.register_function("search_newspaper", handle_search_newspaper)
    llm.register_function("jump_to_page", handle_jump_to_page)

    headlines_brief = "\n".join(
        f"- Page {h.page}: {h.title} ({h.summary})" for h in doc.headlines[:6]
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
            TTSSpeakFrame("Still there? Tell me which headline or page you would like me to read or summarize.")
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
            SuchiSTTObserver(session_id),
            SuchiAssistantTranscriptObserver(send_event, session_id),
        ],
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Suchi voice client connected (lang={})", tts_lang)
        await send_event({"type": "agent_state", "state": "listening"})
        context.add_message(
            {
                "role": "system",
                "content": (
                    "Greet the user warmly as Suchi, mention today's newspaper edition, "
                    "briefly suggest 3 top headlines from the active newspaper, and ask which news "
                    "the user wants to start with or if they want a description of those headlines."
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
