Build a complete, production-structured Go backend for a personal money-management, accounting, scheduled-budget, and savings-goal application using **SQLite** as the database, designed for an Android/web client and future **MCP (Model Context Protocol)** agent integration.

### Tech Stack & Constraints
- Language: Go (standard library `net/http` + `chi` or `gorilla/mux` only if needed; clean modular monolith).
- Database: SQLite (WAL mode enabled, `PRAGMA foreign_keys = ON`, single-writer / serialized transaction safety, embedded or versioned SQL migrations).
- Money precision: **Integer minor units (`int64`, e.g., paise for INR)** everywhere. Never use floating-point currency math.
- Auditability: Never hard-delete transactions; support immutable reversals (`REVERSAL` entries referencing `reverses_tx_id`).
- Idempotency & Safety: Every write endpoint must support `Idempotency-Key` (header or body) and an optional `dry_run` preview mode.
- Auth: Bearer API key / scoped token middleware (single-user or multi-user-ready with `user_id` derived from auth context, never trusted from raw client/agent input).
- Android/offline sync readiness: Include `updated_at` timestamps, cursor/since-based sync filtering, and deduplication support for offline outbox retries.

### Project Structure
money-backend/
├── cmd/api/main.go
├── cmd/mcp/main.go                 # Thin MCP server (Streamable HTTP JSON-RPC) wrapping the service layer
├── internal/
│   ├── db/                         # SQLite open/pragmas, migration runner, tx helpers
│   ├── accounts/                   # Cash, Bank, UPI, Investment, Virtual Goal buckets
│   ├── categories/                 # Expense, Income, Asset categories
│   ├── ledger/                     # Transactions, buy/sell line items, reversals, search, offline sync
│   ├── budgets/                    # Scheduled budgets, caps (soft/hard), rollover/sweep rules, burn rate
│   ├── goals/                      # Savings targets, sinking-fund math, catch-up deltas, stateless simulate
│   ├── audit/                      # Immutable audit log of USER vs MCP_AGENT actions + trace_id
│   └── httpapi/                    # Handlers, DTOs, validation, error envelopes, middleware
├── migrations/
│   └── 001_init.sql
├── docs/openapi.yaml
├── go.mod
└── README.md

### Database Schema (SQLite)
Create `migrations/001_init.sql` with:
1. `accounts` (`id`, `name`, `type` IN ('CASH','BANK','UPI','INVESTMENT','VIRTUAL_GOAL'), `currency`, `is_active`, `created_at`, `updated_at`)
2. `categories` (`id`, `name`, `kind` IN ('EXPENSE','INCOME','ASSET'), `parent_id`, `created_at`)
3. `transactions` (`id`, `idempotency_key` UNIQUE, `tx_type` IN ('EXPENSE','INCOME','BUY_ASSET','SELL_ASSET','TRANSFER','REVERSAL'), `account_id`, `category_id`, `counterparty`, `total_amount_paise`, `occurred_at`, `note`, `source` IN ('MANUAL','MCP_AGENT','CSV_IMPORT'), `reverses_tx_id`, `created_at`, `updated_at`)
4. `transaction_items` (`id`, `tx_id`, `item_name`, `quantity`, `unit_price_paise`, `total_paise`, `item_action` IN ('BUY','SELL'))
5. `budget_schedules` (`id`, `category_id`, `cadence` IN ('WEEKLY','MONTHLY','CUSTOM_DAYS'), `cadence_days`, `cap_paise`, `enforcement` IN ('SOFT','HARD'), `rollover_policy` IN ('NONE','CARRY_UNUSED','SWEEP_TO_GOAL'), `sweep_goal_id`, `effective_from`, `effective_until`, `created_at`)
6. `savings_goals` (`id`, `name`, `target_amount_paise`, `current_amount_paise`, `target_date`, `expected_apr_bps`, `linked_account_id`, `created_at`, `updated_at`)
7. `idempotency_records` (`key` PRIMARY KEY, `method`, `path`, `request_hash`, `status_code`, `response_body`, `created_at`)
8. `audit_logs` (`id`, `actor_type` IN ('USER','MCP_AGENT'), `tool_or_route`, `trace_id`, `payload_json`, `created_at`)

Add indexes for `transactions(occurred_at)`, `transactions(tx_type)`, `transaction_items(item_name)`, `audit_logs(created_at)`, and `idempotency_records(created_at)`.

### Required REST Endpoints
- `GET /healthz`
- `POST /v1/accounts`, `GET /v1/accounts`
- `POST /v1/categories`, `GET /v1/categories`
- `POST /v1/transactions` (supports `items[]`, `dry_run`, `idempotency_key`, soft/hard cap evaluation)
- `GET /v1/transactions` (filters: `from`, `to`, `tx_type`, `category_id`, `q`, `updated_since`, `limit`, `cursor`)
- `POST /v1/transactions/{id}/reverse` (creates compensating `REVERSAL` entry inside a DB transaction)
- `GET /v1/summary/daily?date=YYYY-MM-DD` (totals spent, earned, bought, sold, net cashflow, item breakdown)
- `POST /v1/budgets`, `GET /v1/budgets/status?period=YYYY-MM` (allocated/cap, spent, burn rate, remaining daily allowance, drift alert flag)
- `POST /v1/budgets/close-cycle` (idempotent cycle close that applies rollover or sweeps unspent amount to `sweep_goal_id`)
- `POST /v1/goals`, `GET /v1/goals`, `POST /v1/goals/{id}/allocate`, `POST /v1/goals/simulate` (stateless sinking-fund required periodic deposit, catch-up delta for missed/shortened timeline, projected completion date)
- `GET /v1/safe-to-spend` (combines active balances, upcoming bills/caps, and required goal contributions)

### MCP Server (`cmd/mcp/main.go`)
Implement a thin Streamable HTTP MCP server exposing:
- Read tools: `get_daily_summary`, `search_transactions`, `get_budget_status`, `get_safe_to_spend`, `simulate_savings_goal`
- Write tools (with `confirm bool` defaulting to `false` to return a structured dry-run preview before writing): `log_transaction`, `allocate_to_goal`, `close_budget_cycle`
Every tool call must record an `audit_logs` entry with `actor_type="MCP_AGENT"` and a `trace_id`.

### Deliverables & Verification
- Complete, compiling Go code with `go.mod` and `README.md` (run instructions, curl examples, MCP client config).
- Unit & integration tests using a temp SQLite DB covering:
  1. Integer-paise buy/sell line-item calculation & reversal.
  2. Idempotent retry & conflicting payload rejection.
  3. Hard vs. soft budget cap enforcement and cycle surplus sweep.
  4. Savings goal sinking-fund math & catch-up delta.
  5. `dry_run` / `confirm=false` not mutating SQLite state.