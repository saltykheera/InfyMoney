.PHONY: dev test test-go test-voice build-frontend

dev:
	./scripts/dev.sh

test: test-go test-voice

test-go:
	cd money-backend && go test -v ./...

test-voice:
	cd voice-agent-server && PYTHONPATH=. .venv/bin/python tests/test_extraction.py

build-frontend:
	cd frontend && pnpm typecheck && pnpm build
