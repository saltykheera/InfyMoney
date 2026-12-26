# PaisaLens — Speak. Scan. Save.

Multilingual, voice-first personal finance monorepo powered by **Sarvam AI**, **Pipecat**, **Go + SQLite**, and **Next.js**.

## Monorepo Structure

```text
infimoney/
├── frontend/             # Next.js (shadcn chatbot-template + ElevenLabs Orb) — port 3000
├── voice-agent-server/   # FastAPI + Pipecat + Sarvam AI (Saaras v4, Sarvam 105B, Bulbul v4 Flash) — port 8000
└── money-backend/        # Go modular monolith + SQLite WAL + REST API (port 8080) + MCP Server (port 8090)
```

## Quick Start

1. Configure environment variables (never commit real keys):
   - Copy your `SARVAM_API_KEY` into `voice-agent-server/.env` (or monorepo root `.env`).
   - Copy `frontend/.env.example` to `frontend/.env.local`.
   - Default dev bearer token for `money-backend` is `dev-paisa-token`.

2. Run all three services (plus optional MCP server) in separate terminals, or run `./scripts/dev.sh`:
   ```bash
   # Terminal 1: Go REST API (port 8080)
   cd money-backend && go run ./cmd/api

   # Terminal 2: Go MCP Server (port 8090, Streamable HTTP)
   cd money-backend && go run ./cmd/mcp

   # Terminal 3: FastAPI Pipecat voice-agent-server (port 8000)
   cd voice-agent-server && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

   # Terminal 4: Next.js frontend (port 3000)
   cd frontend && pnpm dev
   ```

3. Open `http://localhost:3000` for Voice & Chat (tap the **ElevenLabs Orb** to speak in Hinglish, Hindi, Tamil, or English), and `http://localhost:3000/dashboard` for the ledger, budgets, savings simulator, and goals.

## Running Tests
```bash
# Go backend tests (integer paise, reversals, idempotency, caps, sweeps, sinking-fund math)
cd money-backend && go test -v ./...

# Python voice server tests
cd voice-agent-server && PYTHONPATH=. .venv/bin/python tests/test_extraction.py

# Frontend typecheck & production build
cd frontend && pnpm typecheck && pnpm build
```

## Notes
- In `frontend/components/ui/orb.tsx`, the official ElevenLabs `Orb` component was pulled from `github.com/elevenlabs/ui` because the registry endpoint (`https://ui.elevenlabs.io/r/orb.json`) returned HTTP 429 during setup.
- All currency values are stored and calculated in **integer paise (`int64`)**. The LLM explains results and proposes drafts; it never performs accounting math directly or mutates the ledger without user confirmation.
