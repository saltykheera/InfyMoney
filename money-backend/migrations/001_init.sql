CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('CASH', 'BANK', 'UPI', 'INVESTMENT', 'VIRTUAL_GOAL')),
    currency TEXT NOT NULL DEFAULT 'INR',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('EXPENSE', 'INCOME', 'ASSET')),
    parent_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    idempotency_key TEXT UNIQUE,
    tx_type TEXT NOT NULL CHECK (tx_type IN ('EXPENSE', 'INCOME', 'BUY_ASSET', 'SELL_ASSET', 'TRANSFER', 'REVERSAL')),
    account_id TEXT NOT NULL REFERENCES accounts(id),
    category_id TEXT REFERENCES categories(id),
    counterparty TEXT NOT NULL DEFAULT '',
    total_amount_paise INTEGER NOT NULL CHECK (total_amount_paise >= 0),
    occurred_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'MANUAL' CHECK (source IN ('MANUAL', 'MCP_AGENT', 'CSV_IMPORT')),
    reverses_tx_id TEXT REFERENCES transactions(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_items (
    id TEXT PRIMARY KEY,
    tx_id TEXT NOT NULL REFERENCES transactions(id),
    item_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise >= 0),
    total_paise INTEGER NOT NULL CHECK (total_paise >= 0),
    item_action TEXT NOT NULL CHECK (item_action IN ('BUY', 'SELL'))
);

CREATE TABLE IF NOT EXISTS budget_schedules (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    category_id TEXT REFERENCES categories(id),
    cadence TEXT NOT NULL CHECK (cadence IN ('WEEKLY', 'MONTHLY', 'CUSTOM_DAYS')),
    cadence_days INTEGER CHECK (cadence_days IS NULL OR cadence_days > 0),
    cap_paise INTEGER NOT NULL CHECK (cap_paise > 0),
    enforcement TEXT NOT NULL CHECK (enforcement IN ('SOFT', 'HARD')),
    rollover_policy TEXT NOT NULL CHECK (rollover_policy IN ('NONE', 'CARRY_UNUSED', 'SWEEP_TO_GOAL')),
    sweep_goal_id TEXT,
    effective_from TEXT NOT NULL,
    effective_until TEXT,
    carryover_paise INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS savings_goals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    target_amount_paise INTEGER NOT NULL CHECK (target_amount_paise > 0),
    current_amount_paise INTEGER NOT NULL DEFAULT 0 CHECK (current_amount_paise >= 0),
    target_date TEXT,
    expected_apr_bps INTEGER NOT NULL DEFAULT 0 CHECK (expected_apr_bps >= 0),
    linked_account_id TEXT REFERENCES accounts(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_cycle_closures (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    budget_id TEXT NOT NULL REFERENCES budget_schedules(id),
    period_key TEXT NOT NULL,
    cap_paise INTEGER NOT NULL,
    carryover_in_paise INTEGER NOT NULL,
    spent_paise INTEGER NOT NULL,
    unspent_paise INTEGER NOT NULL,
    rollover_policy TEXT NOT NULL,
    carried_out_paise INTEGER NOT NULL DEFAULT 0,
    swept_paise INTEGER NOT NULL DEFAULT 0,
    sweep_goal_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(budget_id, period_key)
);

CREATE TABLE IF NOT EXISTS idempotency_records (
    key TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    actor_type TEXT NOT NULL CHECK (actor_type IN ('USER', 'MCP_AGENT')),
    tool_or_route TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_categories_user ON categories(user_id);
CREATE INDEX IF NOT EXISTS idx_transactions_occurred_at ON transactions(occurred_at);
CREATE INDEX IF NOT EXISTS idx_transactions_tx_type ON transactions(tx_type);
CREATE INDEX IF NOT EXISTS idx_transactions_user_updated ON transactions(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_transactions_reverses ON transactions(reverses_tx_id);
CREATE INDEX IF NOT EXISTS idx_transaction_items_item_name ON transaction_items(item_name);
CREATE INDEX IF NOT EXISTS idx_transaction_items_tx_id ON transaction_items(tx_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_idempotency_records_created_at ON idempotency_records(created_at);
CREATE INDEX IF NOT EXISTS idx_budget_schedules_user ON budget_schedules(user_id);
CREATE INDEX IF NOT EXISTS idx_savings_goals_user ON savings_goals(user_id);
