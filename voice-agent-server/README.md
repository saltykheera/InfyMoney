# voice-agent-server (FastAPI + Pipecat + Sarvam AI)

Real-time multilingual voice agent server for **InfyMoney**, following the Sarvam Pipecat Production Guide (`pipecat-ai>=1.18`):

- **STT**: `SarvamRealtimeSTTService` (`saaras:v4`, `endpointing="vad"`, `stream_type="fast"`, `sample_rate=16000`)
- **TTS**: `SarvamTTSService` (`bulbul:v4-flash`, `min_buffer_size=30`, `sample_rate=24000`, persona voices)
- **LLM**: `SarvamLLMService` (`sarvam-105b`, `reasoning_effort="none"` for low-latency voice replies)
- **Turns**: `ExternalUserTurnStartStrategy` + `ExternalUserTurnStopStrategy(timeout=0.2)` (no Silero fighting Sarvam's VAD)
- **Reliability**: `ProcessorUnusablePolicy.END`, `user_idle_timeout=12.0`, `on_connection_error`/`on_usable_changed`, `SarvamRequestIdObserver`, and TRACE sink for TTS `request_id`

## Run
```bash
uv pip install -e .
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

## Endpoints
- `GET /healthz`
- `WS /ws/voice?language=auto` — binary Int16 PCM bridge (16 kHz in, 24 kHz out) + JSON UI events
- `POST /api/chat` — grounded financial Q&A, affordability checks, natural-language draft extraction, optional TTS WAV
- `POST /api/extract/text` — extract editable integer-paise drafts from Hinglish/English text
- `POST /api/extract/receipt` — receipt/UPI screenshot upload (Sarvam Vision with safe manual-review fallback)
- `POST /api/drafts/confirm` — commit confirmed drafts into `money-backend`
- `POST /api/tts` — on-demand Sarvam Bulbul v4 Flash speech synthesis
