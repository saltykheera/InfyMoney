# money-backend (Go + SQLite + MCP)

Production-structured Go modular monolith for PaisaLens personal money management, accounting, scheduled budgets, and savings goals.

## Key Design Guarantees
- **Integer minor units (`int64` paise)** everywhere — zero floating-point currency math.
- **SQLite WAL mode** with `PRAGMA foreign_keys = ON`, serialized writes, and embedded SQL migrations (`migrations/001_init.sql`).
- **Immutable ledger**: transactions are never hard-deleted; use `POST /v1/transactions/{id}/reverse`.
- **Idempotency & dry-run**: write routes honor `Idempotency-Key` (header or body) and `dry_run: true`.
- **Auth**: Bearer API key middleware (`MONEY_API_KEYS="token:user_id"` or `MONEY_API_KEY`; dev default: `dev-paisa-token`).

## Run
```bash
# REST API (port 8080)
go run ./cmd/api

# Streamable HTTP MCP Server (port 8090)
go run ./cmd/mcp
```

## Test
```bash
go test -v ./...
```

## Curl Examples
```bash
AUTH="Authorization: Bearer dev-paisa-token"

curl -s http://localhost:8080/healthz
curl -s -H "$AUTH" http://localhost:8080/v1/accounts
curl -s -H "$AUTH" http://localhost:8080/v1/safe-to-spend
curl -s -H "$AUTH" -X POST http://localhost:8080/v1/goals/simulate \
  -H "Content-Type: application/json" \
  -d '{"target_amount_paise":6000000,"current_amount_paise":1800000,"target_date":"2027-07-23","missed_periods":1}'
```

## MCP Client Config (Streamable HTTP)
```json
{
  "mcpServers": {
    "paisa-money": {
      "url": "http://localhost:8090/mcp",
      "headers": {
        "Authorization": "Bearer dev-paisa-token"
      }
    }
  }
}
```
Exposed tools:
- Read: `get_daily_summary`, `search_transactions`, `get_budget_status`, `get_safe_to_spend`, `simulate_savings_goal`
- Write (default `confirm: false` dry-run): `log_transaction`, `allocate_to_goal`, `close_budget_cycle`
