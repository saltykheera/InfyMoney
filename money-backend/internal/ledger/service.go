package ledger

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/google/uuid"
	"infimoney/money-backend/internal/accounts"
	"infimoney/money-backend/internal/audit"
	"infimoney/money-backend/internal/budgets"
	"infimoney/money-backend/internal/db"
	"infimoney/money-backend/internal/goals"
)

var (
	ErrInvalidTxType     = errors.New("tx_type must be EXPENSE, INCOME, BUY_ASSET, SELL_ASSET, TRANSFER, or REVERSAL")
	ErrInvalidAmount     = errors.New("total_amount_paise must be positive")
	ErrInvalidAccount    = errors.New("account_id is required")
	ErrNotFound          = errors.New("transaction not found")
	ErrAlreadyReversed   = errors.New("transaction has already been reversed")
	ErrCannotReverseRev  = errors.New("cannot reverse a REVERSAL transaction")
	ErrInvalidDate       = errors.New("date must be YYYY-MM-DD")
	ErrInvalidItemAction = errors.New("item_action must be BUY or SELL")
)

var validTxTypes = map[string]bool{
	"EXPENSE":    true,
	"INCOME":     true,
	"BUY_ASSET":  true,
	"SELL_ASSET": true,
	"TRANSFER":   true,
	"REVERSAL":   true,
}

var validSources = map[string]bool{
	"MANUAL":     true,
	"MCP_AGENT":  true,
	"CSV_IMPORT": true,
}

type LineItemInput struct {
	ItemName       string `json:"item_name"`
	Quantity       int64  `json:"quantity"`
	UnitPricePaise int64  `json:"unit_price_paise"`
	ItemAction     string `json:"item_action"` // BUY or SELL
}

type LineItem struct {
	ID             string `json:"id"`
	TxID           string `json:"tx_id"`
	ItemName       string `json:"item_name"`
	Quantity       int64  `json:"quantity"`
	UnitPricePaise int64  `json:"unit_price_paise"`
	TotalPaise     int64  `json:"total_paise"`
	ItemAction     string `json:"item_action"`
}

type Transaction struct {
	ID               string     `json:"id"`
	UserID           string     `json:"user_id"`
	IdempotencyKey   *string    `json:"idempotency_key,omitempty"`
	TxType           string     `json:"tx_type"`
	AccountID        string     `json:"account_id"`
	AccountName      string     `json:"account_name,omitempty"`
	CategoryID       *string    `json:"category_id,omitempty"`
	CategoryName     string     `json:"category_name,omitempty"`
	Counterparty     string     `json:"counterparty"`
	TotalAmountPaise int64      `json:"total_amount_paise"`
	OccurredAt       string     `json:"occurred_at"`
	Note             string     `json:"note"`
	Source           string     `json:"source"`
	ReversesTxID     *string    `json:"reverses_tx_id,omitempty"`
	IsReversed       bool       `json:"is_reversed"`
	Items            []LineItem `json:"items,omitempty"`
	CreatedAt        string     `json:"created_at"`
	UpdatedAt        string     `json:"updated_at"`
}

type CreateInput struct {
	IdempotencyKey   string          `json:"idempotency_key,omitempty"`
	TxType           string          `json:"tx_type"`
	AccountID        string          `json:"account_id"`
	CategoryID       *string         `json:"category_id,omitempty"`
	Counterparty     string          `json:"counterparty"`
	TotalAmountPaise int64           `json:"total_amount_paise"`
	OccurredAt       string          `json:"occurred_at,omitempty"`
	Note             string          `json:"note,omitempty"`
	Source           string          `json:"source,omitempty"`
	Items            []LineItemInput `json:"items,omitempty"`
	DryRun           bool            `json:"dry_run,omitempty"`
}

type CreateResult struct {
	DryRun          bool                    `json:"dry_run"`
	Transaction     Transaction             `json:"transaction"`
	CapEvaluations  []budgets.CapEvaluation `json:"cap_evaluations"`
	Warnings        []string                `json:"warnings"`
	BlockedByCap    bool                    `json:"blocked_by_cap"`
}

type Filter struct {
	From         string
	To           string
	TxType       string
	CategoryID   string
	Query        string
	UpdatedSince string
	Limit        int
	Cursor       string // occurred_at|id
}

type ListResult struct {
	Transactions []Transaction `json:"transactions"`
	NextCursor   string        `json:"next_cursor,omitempty"`
}

type DailyItemSummary struct {
	ItemName   string `json:"item_name"`
	ItemAction string `json:"item_action"`
	Quantity   int64  `json:"quantity"`
	TotalPaise int64  `json:"total_paise"`
}

type CategoryTotal struct {
	CategoryID   string `json:"category_id"`
	CategoryName string `json:"category_name"`
	TotalPaise   int64  `json:"total_paise"`
	TxCount      int    `json:"tx_count"`
}

type DailySummary struct {
	Date            string             `json:"date"`
	TotalSpentPaise int64              `json:"total_spent_paise"`
	TotalEarnedPaise int64             `json:"total_earned_paise"`
	TotalBoughtPaise int64             `json:"total_bought_paise"`
	TotalSoldPaise  int64              `json:"total_sold_paise"`
	NetCashflowPaise int64             `json:"net_cashflow_paise"`
	TxCount         int                `json:"tx_count"`
	ByCategory      []CategoryTotal    `json:"by_category"`
	Items           []DailyItemSummary `json:"items"`
}

type PeriodSummary struct {
	From                 string          `json:"from"`
	To                   string          `json:"to"`
	TotalSpentPaise      int64           `json:"total_spent_paise"`
	TotalEarnedPaise     int64           `json:"total_earned_paise"`
	NetCashflowPaise     int64           `json:"net_cashflow_paise"`
	PrevPeriodSpentPaise int64           `json:"prev_period_spent_paise"`
	SpentDeltaPaise      int64           `json:"spent_delta_paise"`
	TxCount              int             `json:"tx_count"`
	ByCategory           []CategoryTotal `json:"by_category"`
}

type SafeToSpend struct {
	LiquidBalancePaise         int64    `json:"liquid_balance_paise"`
	TotalBudgetRemainingPaise  int64    `json:"total_budget_remaining_paise"`
	RequiredGoalMonthlyPaise   int64    `json:"required_goal_monthly_paise"`
	SafeToSpendPaise           int64    `json:"safe_to_spend_paise"`
	SafePerDayPaise            int64    `json:"safe_per_day_paise"`
	DaysRemainingInMonth       int      `json:"days_remaining_in_month"`
	Currency                   string   `json:"currency"`
	MissingInputs              []string `json:"missing_inputs"`
	Note                       string   `json:"note"`
}

type Insight struct {
	Title      string `json:"title"`
	Message    string `json:"message"`
	Category   string `json:"category,omitempty"`
	AmountPaise int64 `json:"amount_paise"`
	DateRange  string `json:"date_range"`
	Action     string `json:"action"`
}

type AffordabilityInput struct {
	ItemName    string `json:"item_name"`
	AmountPaise int64  `json:"amount_paise"`
}

type AffordabilityResult struct {
	ItemName                 string   `json:"item_name"`
	AmountPaise              int64    `json:"amount_paise"`
	Verdict                  string   `json:"verdict"` // FITS, TIGHT, EXCEEDS, INSUFFICIENT_DATA
	LiquidBalancePaise       int64    `json:"liquid_balance_paise"`
	BudgetRemainingPaise     int64    `json:"budget_remaining_paise"`
	GoalContributionDuePaise int64    `json:"goal_contribution_due_paise"`
	SafeToSpendPaise         int64    `json:"safe_to_spend_paise"`
	RemainingAfterPaise      int64    `json:"remaining_after_paise"`
	MissingInputs            []string `json:"missing_inputs"`
	Explanation              string   `json:"explanation"`
}

type SavingsScenarioItem struct {
	CategoryName        string `json:"category_name"`
	ReductionPaise      int64  `json:"reduction_paise"`
	Frequency           string `json:"frequency"` // DAILY, WEEKLY, MONTHLY
	BaselineMonthlyPaise int64 `json:"baseline_monthly_paise"`
	MonthlySavingPaise  int64  `json:"monthly_saving_paise"`
	AnnualSavingPaise   int64  `json:"annual_saving_paise"`
	ExceedsBaseline     bool   `json:"exceeds_baseline"`
	Warning             string `json:"warning,omitempty"`
}

type SavingsSimulateResult struct {
	Items                   []SavingsScenarioItem `json:"items"`
	TotalMonthlySavingPaise int64                 `json:"total_monthly_saving_paise"`
	TotalAnnualSavingPaise  int64                 `json:"total_annual_saving_paise"`
	Assumptions             string                `json:"assumptions"`
}

type Service struct {
	db       *db.DB
	accounts *accounts.Service
	budgets  *budgets.Service
	goals    *goals.Service
}

func NewService(d *db.DB, acc *accounts.Service, bud *budgets.Service, g *goals.Service) *Service {
	return &Service{db: d, accounts: acc, budgets: bud, goals: g}
}

func parseOccurredAt(raw string) (time.Time, string) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		now := time.Now().UTC()
		return now, now.Format(time.RFC3339)
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02"} {
		if t, err := time.Parse(layout, raw); err == nil {
			t = t.UTC()
			if layout == "2006-01-02" {
				t = time.Date(t.Year(), t.Month(), t.Day(), 12, 0, 0, 0, time.UTC)
			}
			return t, t.Format(time.RFC3339)
		}
	}
	now := time.Now().UTC()
	return now, now.Format(time.RFC3339)
}

func (s *Service) Create(ctx context.Context, userID, actorType, traceID string, in CreateInput) (CreateResult, error) {
	txType := strings.ToUpper(strings.TrimSpace(in.TxType))
	if !validTxTypes[txType] {
		return CreateResult{}, ErrInvalidTxType
	}
	if strings.TrimSpace(in.AccountID) == "" {
		return CreateResult{}, ErrInvalidAccount
	}
	source := strings.ToUpper(strings.TrimSpace(in.Source))
	if source == "" {
		if actorType == audit.ActorMCPAgent {
			source = "MCP_AGENT"
		} else {
			source = "MANUAL"
		}
	}
	if !validSources[source] {
		source = "MANUAL"
	}

	// Build integer-paise line items.
	items := make([]LineItem, 0, len(in.Items))
	var itemsTotal int64
	for _, li := range in.Items {
		name := strings.TrimSpace(li.ItemName)
		if name == "" || li.Quantity <= 0 || li.UnitPricePaise < 0 {
			return CreateResult{}, errors.New("each item requires item_name, quantity > 0, and unit_price_paise >= 0")
		}
		action := strings.ToUpper(strings.TrimSpace(li.ItemAction))
		if action == "" {
			if txType == "SELL_ASSET" || txType == "INCOME" {
				action = "SELL"
			} else {
				action = "BUY"
			}
		}
		if action != "BUY" && action != "SELL" {
			return CreateResult{}, ErrInvalidItemAction
		}
		lineTotal := li.Quantity * li.UnitPricePaise
		itemsTotal += lineTotal
		items = append(items, LineItem{
			ID:             "itm_" + uuid.NewString()[:12],
			ItemName:       name,
			Quantity:       li.Quantity,
			UnitPricePaise: li.UnitPricePaise,
			TotalPaise:     lineTotal,
			ItemAction:     action,
		})
	}

	totalPaise := in.TotalAmountPaise
	if len(items) > 0 && totalPaise == 0 {
		totalPaise = itemsTotal
	}
	if len(items) > 0 && totalPaise != itemsTotal {
		return CreateResult{}, fmt.Errorf("total_amount_paise (%d) does not match sum of line items (%d)", totalPaise, itemsTotal)
	}
	if totalPaise <= 0 {
		return CreateResult{}, ErrInvalidAmount
	}

	occTime, occISO := parseOccurredAt(in.OccurredAt)
	now := db.NowUTC()
	var catID *string
	if in.CategoryID != nil && strings.TrimSpace(*in.CategoryID) != "" {
		v := strings.TrimSpace(*in.CategoryID)
		catID = &v
	}
	var idemKey *string
	if strings.TrimSpace(in.IdempotencyKey) != "" {
		v := strings.TrimSpace(in.IdempotencyKey)
		idemKey = &v
	}

	rec := Transaction{
		ID:               "tx_" + uuid.NewString()[:12],
		UserID:           userID,
		IdempotencyKey:   idemKey,
		TxType:           txType,
		AccountID:        strings.TrimSpace(in.AccountID),
		CategoryID:       catID,
		Counterparty:     strings.TrimSpace(in.Counterparty),
		TotalAmountPaise: totalPaise,
		OccurredAt:       occISO,
		Note:             strings.TrimSpace(in.Note),
		Source:           source,
		Items:            items,
		CreatedAt:        now,
		UpdatedAt:        now,
	}
	for i := range rec.Items {
		rec.Items[i].TxID = rec.ID
	}

	res := CreateResult{
		DryRun:         in.DryRun,
		Transaction:    rec,
		CapEvaluations: make([]budgets.CapEvaluation, 0),
		Warnings:       make([]string, 0),
	}

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		// Verify account belongs to user.
		var accExists int
		if err := tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM accounts WHERE id = ? AND user_id = ?`, rec.AccountID, userID).Scan(&accExists); err != nil {
			return err
		}
		if accExists == 0 {
			return accounts.ErrNotFound
		}

		// Evaluate soft/hard budget caps for expenses.
		if rec.TxType == "EXPENSE" {
			evals, err := budgets.EvaluateCapsTx(ctx, tx, userID, rec.CategoryID, rec.TotalAmountPaise, occTime)
			if err != nil {
				return err
			}
			res.CapEvaluations = evals
			for _, ev := range evals {
				if ev.Blocked {
					res.BlockedByCap = true
					res.Warnings = append(res.Warnings, ev.Message)
				} else if ev.Exceeded {
					res.Warnings = append(res.Warnings, ev.Message)
				}
			}
		}

		if in.DryRun {
			return nil
		}
		if res.BlockedByCap {
			return budgets.ErrHardCapExceeded
		}

		if _, err := tx.ExecContext(ctx, `
			INSERT INTO transactions (id, user_id, idempotency_key, tx_type, account_id, category_id, counterparty, total_amount_paise, occurred_at, note, source, reverses_tx_id, created_at, updated_at)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
		`, rec.ID, rec.UserID, rec.IdempotencyKey, rec.TxType, rec.AccountID, rec.CategoryID, rec.Counterparty, rec.TotalAmountPaise, rec.OccurredAt, rec.Note, rec.Source, rec.CreatedAt, rec.UpdatedAt); err != nil {
			return err
		}
		for _, it := range rec.Items {
			if _, err := tx.ExecContext(ctx, `
				INSERT INTO transaction_items (id, tx_id, item_name, quantity, unit_price_paise, total_paise, item_action)
				VALUES (?, ?, ?, ?, ?, ?, ?)
			`, it.ID, rec.ID, it.ItemName, it.Quantity, it.UnitPricePaise, it.TotalPaise, it.ItemAction); err != nil {
				return err
			}
		}
		return audit.RecordTx(ctx, tx, userID, actorType, "transaction.create", traceID, map[string]any{
			"tx_id":              rec.ID,
			"tx_type":            rec.TxType,
			"total_amount_paise": rec.TotalAmountPaise,
			"items_count":        len(rec.Items),
			"warnings":           res.Warnings,
		})
	})

	if errors.Is(err, budgets.ErrHardCapExceeded) {
		return res, err
	}
	if err != nil {
		return CreateResult{}, err
	}
	return res, nil
}

// Reverse creates an immutable compensating REVERSAL entry referencing reverses_tx_id.
func (s *Service) Reverse(ctx context.Context, userID, actorType, traceID, origID, reason string) (Transaction, error) {
	var rev Transaction
	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		var orig Transaction
		var catID, revOf sql.NullString
		err := tx.QueryRowContext(ctx, `
			SELECT id, user_id, tx_type, account_id, category_id, counterparty, total_amount_paise, occurred_at, note, source, reverses_tx_id
			FROM transactions
			WHERE id = ? AND user_id = ?
		`, origID, userID).Scan(&orig.ID, &orig.UserID, &orig.TxType, &orig.AccountID, &catID, &orig.Counterparty, &orig.TotalAmountPaise, &orig.OccurredAt, &orig.Note, &orig.Source, &revOf)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrNotFound
		}
		if err != nil {
			return err
		}
		if orig.TxType == "REVERSAL" {
			return ErrCannotReverseRev
		}
		var already int
		if err := tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM transactions WHERE reverses_tx_id = ? AND tx_type = 'REVERSAL'`, orig.ID).Scan(&already); err != nil {
			return err
		}
		if already > 0 {
			return ErrAlreadyReversed
		}
		if catID.Valid {
			v := catID.String
			orig.CategoryID = &v
		}

		now := db.NowUTC()
		note := strings.TrimSpace(reason)
		if note == "" {
			note = "Reversal of " + orig.ID
		}
		src := "MANUAL"
		if actorType == audit.ActorMCPAgent {
			src = "MCP_AGENT"
		}
		rev = Transaction{
			ID:               "tx_" + uuid.NewString()[:12],
			UserID:           userID,
			TxType:           "REVERSAL",
			AccountID:        orig.AccountID,
			CategoryID:       orig.CategoryID,
			Counterparty:     orig.Counterparty,
			TotalAmountPaise: orig.TotalAmountPaise,
			OccurredAt:       now,
			Note:             note,
			Source:           src,
			ReversesTxID:     &orig.ID,
			CreatedAt:        now,
			UpdatedAt:        now,
		}
		if _, err := tx.ExecContext(ctx, `
			INSERT INTO transactions (id, user_id, idempotency_key, tx_type, account_id, category_id, counterparty, total_amount_paise, occurred_at, note, source, reverses_tx_id, created_at, updated_at)
			VALUES (?, ?, NULL, 'REVERSAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		`, rev.ID, rev.UserID, rev.AccountID, rev.CategoryID, rev.Counterparty, rev.TotalAmountPaise, rev.OccurredAt, rev.Note, rev.Source, rev.ReversesTxID, rev.CreatedAt, rev.UpdatedAt); err != nil {
			return err
		}
		// Touch original updated_at for offline sync awareness.
		if _, err := tx.ExecContext(ctx, `UPDATE transactions SET updated_at = ? WHERE id = ?`, now, orig.ID); err != nil {
			return err
		}
		return audit.RecordTx(ctx, tx, userID, actorType, "transaction.reverse", traceID, map[string]any{
			"reversal_tx_id": rev.ID,
			"reverses_tx_id": orig.ID,
			"amount_paise":   rev.TotalAmountPaise,
		})
	})
	return rev, err
}

func (s *Service) List(ctx context.Context, userID string, f Filter) (ListResult, error) {
	limit := f.Limit
	if limit <= 0 || limit > 200 {
		limit = 50
	}

	var conds []string
	var args []any
	conds = append(conds, "t.user_id = ?")
	args = append(args, userID)

	if strings.TrimSpace(f.From) != "" {
		from := strings.TrimSpace(f.From)
		if len(from) == 10 {
			from += "T00:00:00Z"
		}
		conds = append(conds, "t.occurred_at >= ?")
		args = append(args, from)
	}
	if strings.TrimSpace(f.To) != "" {
		to := strings.TrimSpace(f.To)
		if len(to) == 10 {
			to += "T23:59:59.999999999Z"
		}
		conds = append(conds, "t.occurred_at <= ?")
		args = append(args, to)
	}
	if strings.TrimSpace(f.TxType) != "" {
		conds = append(conds, "t.tx_type = ?")
		args = append(args, strings.ToUpper(strings.TrimSpace(f.TxType)))
	}
	if strings.TrimSpace(f.CategoryID) != "" {
		conds = append(conds, "t.category_id = ?")
		args = append(args, strings.TrimSpace(f.CategoryID))
	}
	if strings.TrimSpace(f.UpdatedSince) != "" {
		conds = append(conds, "t.updated_at > ?")
		args = append(args, strings.TrimSpace(f.UpdatedSince))
	}
	if strings.TrimSpace(f.Query) != "" {
		like := "%" + strings.ToLower(strings.TrimSpace(f.Query)) + "%"
		conds = append(conds, `(
			LOWER(t.counterparty) LIKE ? OR
			LOWER(t.note) LIKE ? OR
			LOWER(COALESCE(c.name, '')) LIKE ? OR
			EXISTS (SELECT 1 FROM transaction_items ti WHERE ti.tx_id = t.id AND LOWER(ti.item_name) LIKE ?)
		)`)
		args = append(args, like, like, like, like)
	}
	if strings.TrimSpace(f.Cursor) != "" {
		parts := strings.SplitN(f.Cursor, "|", 2)
		if len(parts) == 2 {
			conds = append(conds, "(t.occurred_at < ? OR (t.occurred_at = ? AND t.id < ?))")
			args = append(args, parts[0], parts[0], parts[1])
		}
	}

	query := fmt.Sprintf(`
		SELECT t.id, t.user_id, t.idempotency_key, t.tx_type, t.account_id, COALESCE(a.name, ''),
		       t.category_id, COALESCE(c.name, ''), t.counterparty, t.total_amount_paise,
		       t.occurred_at, t.note, t.source, t.reverses_tx_id, t.created_at, t.updated_at,
		       EXISTS(SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL') AS is_reversed
		FROM transactions t
		LEFT JOIN accounts a ON a.id = t.account_id
		LEFT JOIN categories c ON c.id = t.category_id
		WHERE %s
		ORDER BY t.occurred_at DESC, t.id DESC
		LIMIT ?
	`, strings.Join(conds, " AND "))
	args = append(args, limit+1)

	rows, err := s.db.SQL.QueryContext(ctx, query, args...)
	if err != nil {
		return ListResult{}, fmt.Errorf("list transactions: %w", err)
	}
	defer rows.Close()

	txs := make([]Transaction, 0)
	for rows.Next() {
		var t Transaction
		var idem, catID, revID sql.NullString
		var isRev int
		if err := rows.Scan(&t.ID, &t.UserID, &idem, &t.TxType, &t.AccountID, &t.AccountName,
			&catID, &t.CategoryName, &t.Counterparty, &t.TotalAmountPaise,
			&t.OccurredAt, &t.Note, &t.Source, &revID, &t.CreatedAt, &t.UpdatedAt, &isRev); err != nil {
			return ListResult{}, err
		}
		if idem.Valid {
			v := idem.String
			t.IdempotencyKey = &v
		}
		if catID.Valid {
			v := catID.String
			t.CategoryID = &v
		}
		if revID.Valid {
			v := revID.String
			t.ReversesTxID = &v
		}
		t.IsReversed = isRev == 1
		txs = append(txs, t)
	}
	if err := rows.Err(); err != nil {
		return ListResult{}, err
	}

	nextCursor := ""
	if len(txs) > limit {
		txs = txs[:limit]
		last := txs[len(txs)-1]
		nextCursor = last.OccurredAt + "|" + last.ID
	}

	// Attach line items.
	for i := range txs {
		items, err := s.getItems(ctx, txs[i].ID)
		if err != nil {
			return ListResult{}, err
		}
		if len(items) > 0 {
			txs[i].Items = items
		}
	}

	return ListResult{Transactions: txs, NextCursor: nextCursor}, nil
}

func (s *Service) getItems(ctx context.Context, txID string) ([]LineItem, error) {
	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT id, tx_id, item_name, quantity, unit_price_paise, total_paise, item_action
		FROM transaction_items
		WHERE tx_id = ?
		ORDER BY id ASC
	`, txID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]LineItem, 0)
	for rows.Next() {
		var it LineItem
		if err := rows.Scan(&it.ID, &it.TxID, &it.ItemName, &it.Quantity, &it.UnitPricePaise, &it.TotalPaise, &it.ItemAction); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (s *Service) DailySummary(ctx context.Context, userID, dateStr string) (DailySummary, error) {
	if strings.TrimSpace(dateStr) == "" {
		dateStr = time.Now().UTC().Format("2006-01-02")
	}
	if _, err := time.Parse("2006-01-02", dateStr); err != nil {
		return DailySummary{}, ErrInvalidDate
	}
	startISO := dateStr + "T00:00:00Z"
	endISO := dateStr + "T23:59:59.999999999Z"

	summary := DailySummary{
		Date:       dateStr,
		ByCategory: make([]CategoryTotal, 0),
		Items:      make([]DailyItemSummary, 0),
	}

	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT t.tx_type, t.total_amount_paise
		FROM transactions t
		WHERE t.user_id = ?
		  AND t.occurred_at >= ? AND t.occurred_at <= ?
		  AND t.tx_type != 'REVERSAL'
		  AND NOT EXISTS (
		      SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL'
		  )
	`, userID, startISO, endISO)
	if err != nil {
		return DailySummary{}, err
	}
	defer rows.Close()

	for rows.Next() {
		var txType string
		var amt int64
		if err := rows.Scan(&txType, &amt); err != nil {
			return DailySummary{}, err
		}
		summary.TxCount++
		switch txType {
		case "EXPENSE":
			summary.TotalSpentPaise += amt
		case "INCOME":
			summary.TotalEarnedPaise += amt
		case "BUY_ASSET":
			summary.TotalBoughtPaise += amt
		case "SELL_ASSET":
			summary.TotalSoldPaise += amt
		}
	}
	if err := rows.Err(); err != nil {
		return DailySummary{}, err
	}
	summary.NetCashflowPaise = summary.TotalEarnedPaise + summary.TotalSoldPaise - summary.TotalSpentPaise - summary.TotalBoughtPaise

	// Category breakdown (expenses).
	summary.ByCategory, err = s.categoryTotals(ctx, userID, startISO, endISO)
	if err != nil {
		return DailySummary{}, err
	}

	// Item breakdown.
	iRows, err := s.db.SQL.QueryContext(ctx, `
		SELECT ti.item_name, ti.item_action, SUM(ti.quantity), SUM(ti.total_paise)
		FROM transaction_items ti
		JOIN transactions t ON t.id = ti.tx_id
		WHERE t.user_id = ?
		  AND t.occurred_at >= ? AND t.occurred_at <= ?
		  AND t.tx_type != 'REVERSAL'
		  AND NOT EXISTS (
		      SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL'
		  )
		GROUP BY ti.item_name, ti.item_action
		ORDER BY SUM(ti.total_paise) DESC
	`, userID, startISO, endISO)
	if err != nil {
		return DailySummary{}, err
	}
	defer iRows.Close()
	for iRows.Next() {
		var it DailyItemSummary
		if err := iRows.Scan(&it.ItemName, &it.ItemAction, &it.Quantity, &it.TotalPaise); err != nil {
			return DailySummary{}, err
		}
		summary.Items = append(summary.Items, it)
	}
	return summary, iRows.Err()
}

func (s *Service) PeriodSummary(ctx context.Context, userID, fromDate, toDate string) (PeriodSummary, error) {
	now := time.Now().UTC()
	if strings.TrimSpace(fromDate) == "" {
		fromDate = time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC).Format("2006-01-02")
	}
	if strings.TrimSpace(toDate) == "" {
		toDate = now.Format("2006-01-02")
	}
	fTime, err := time.Parse("2006-01-02", fromDate)
	if err != nil {
		return PeriodSummary{}, ErrInvalidDate
	}
	tTime, err := time.Parse("2006-01-02", toDate)
	if err != nil {
		return PeriodSummary{}, ErrInvalidDate
	}
	spanDays := int(tTime.Sub(fTime).Hours()/24) + 1
	if spanDays < 1 {
		spanDays = 1
	}

	startISO := fromDate + "T00:00:00Z"
	endISO := toDate + "T23:59:59.999999999Z"
	prevFrom := fTime.AddDate(0, 0, -spanDays).Format("2006-01-02") + "T00:00:00Z"
	prevTo := fTime.AddDate(0, 0, -1).Format("2006-01-02") + "T23:59:59.999999999Z"

	ps := PeriodSummary{From: fromDate, To: toDate, ByCategory: make([]CategoryTotal, 0)}
	_ = s.db.SQL.QueryRowContext(ctx, `
		SELECT COALESCE(SUM(CASE WHEN tx_type='EXPENSE' THEN total_amount_paise ELSE 0 END), 0),
		       COALESCE(SUM(CASE WHEN tx_type='INCOME' THEN total_amount_paise ELSE 0 END), 0),
		       COUNT(*)
		FROM transactions t
		WHERE t.user_id = ?
		  AND t.occurred_at >= ? AND t.occurred_at <= ?
		  AND t.tx_type != 'REVERSAL'
		  AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL')
	`, userID, startISO, endISO).Scan(&ps.TotalSpentPaise, &ps.TotalEarnedPaise, &ps.TxCount)

	_ = s.db.SQL.QueryRowContext(ctx, `
		SELECT COALESCE(SUM(total_amount_paise), 0)
		FROM transactions t
		WHERE t.user_id = ?
		  AND t.tx_type = 'EXPENSE'
		  AND t.occurred_at >= ? AND t.occurred_at <= ?
		  AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL')
	`, userID, prevFrom, prevTo).Scan(&ps.PrevPeriodSpentPaise)

	ps.NetCashflowPaise = ps.TotalEarnedPaise - ps.TotalSpentPaise
	ps.SpentDeltaPaise = ps.TotalSpentPaise - ps.PrevPeriodSpentPaise
	ps.ByCategory, err = s.categoryTotals(ctx, userID, startISO, endISO)
	return ps, err
}

func (s *Service) categoryTotals(ctx context.Context, userID, startISO, endISO string) ([]CategoryTotal, error) {
	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT COALESCE(t.category_id, ''), COALESCE(c.name, 'Uncategorized'), SUM(t.total_amount_paise), COUNT(*)
		FROM transactions t
		LEFT JOIN categories c ON c.id = t.category_id
		WHERE t.user_id = ?
		  AND t.tx_type = 'EXPENSE'
		  AND t.occurred_at >= ? AND t.occurred_at <= ?
		  AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL')
		GROUP BY COALESCE(t.category_id, ''), COALESCE(c.name, 'Uncategorized')
		ORDER BY SUM(t.total_amount_paise) DESC
	`, userID, startISO, endISO)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]CategoryTotal, 0)
	for rows.Next() {
		var ct CategoryTotal
		if err := rows.Scan(&ct.CategoryID, &ct.CategoryName, &ct.TotalPaise, &ct.TxCount); err != nil {
			return nil, err
		}
		out = append(out, ct)
	}
	return out, rows.Err()
}

func (s *Service) SafeToSpend(ctx context.Context, userID string, now time.Time) (SafeToSpend, error) {
	accs, err := s.accounts.List(ctx, userID, "")
	if err != nil {
		return SafeToSpend{}, err
	}
	var liquid int64
	hasLiquidTx := false
	for _, a := range accs {
		if a.IsActive && (a.Type == "CASH" || a.Type == "BANK" || a.Type == "UPI") {
			liquid += a.BalancePaise
			if a.BalancePaise != 0 {
				hasLiquidTx = true
			}
		}
	}

	bStatus, err := s.budgets.Status(ctx, userID, now.UTC().Format("2006-01"), now)
	if err != nil {
		return SafeToSpend{}, err
	}
	goalList, err := s.goals.List(ctx, userID)
	if err != nil {
		return SafeToSpend{}, err
	}
	var reqGoalMonthly int64
	for _, g := range goalList {
		if g.RemainingPaise <= 0 {
			continue
		}
		sim, err := goals.Simulate(goals.SimulateInput{
			TargetAmountPaise:  g.TargetAmountPaise,
			CurrentAmountPaise: g.CurrentAmountPaise,
			TargetDate:         g.TargetDate,
			ExpectedAPRBps:     g.ExpectedAPRBps,
			Cadence:            "MONTHLY",
		}, now)
		if err == nil {
			reqGoalMonthly += sim.RequiredMonthlyPaise
		}
	}

	missing := make([]string, 0)
	if !hasLiquidTx {
		missing = append(missing, "income or starting account balance not recorded")
	}
	if len(bStatus.Items) == 0 {
		missing = append(missing, "monthly budget schedule not set")
	}

	// Calculate days remaining in current month.
	firstNext := time.Date(now.Year(), now.Month()+1, 1, 0, 0, 0, 0, time.UTC)
	today := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.UTC)
	daysRem := int(firstNext.Sub(today).Hours() / 24)
	if daysRem < 1 {
		daysRem = 1
	}

	base := liquid
	if bStatus.TotalCapPaise > 0 && (!hasLiquidTx || bStatus.TotalRemainPaise < base) {
		base = bStatus.TotalRemainPaise
	}
	safe := base - reqGoalMonthly
	if safe < 0 {
		safe = 0
	}
	note := "Calculated from active Cash/Bank/UPI balances, remaining budget cap, and required monthly savings goal contributions."
	if !hasLiquidTx && bStatus.TotalCapPaise > 0 {
		note = "Based on remaining monthly budget only — this is NOT your actual bank balance."
	}

	return SafeToSpend{
		LiquidBalancePaise:        liquid,
		TotalBudgetRemainingPaise: bStatus.TotalRemainPaise,
		RequiredGoalMonthlyPaise:  reqGoalMonthly,
		SafeToSpendPaise:          safe,
		SafePerDayPaise:           safe / int64(daysRem),
		DaysRemainingInMonth:      daysRem,
		Currency:                  "INR",
		MissingInputs:             missing,
		Note:                      note,
	}, nil
}

func (s *Service) Insights(ctx context.Context, userID string, now time.Time) ([]Insight, error) {
	monthStart := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC).Format("2006-01-02")
	today := now.UTC().Format("2006-01-02")
	ps, err := s.PeriodSummary(ctx, userID, monthStart, today)
	if err != nil {
		return nil, err
	}
	bs, err := s.budgets.Status(ctx, userID, now.UTC().Format("2006-01"), now)
	if err != nil {
		return nil, err
	}
	dateRange := monthStart + " to " + today
	out := make([]Insight, 0)

	if len(ps.ByCategory) > 0 {
		top := ps.ByCategory[0]
		cut20 := top.TotalPaise / 5
		out = append(out, Insight{
			Title:       "Top Spending Category",
			Message:     fmt.Sprintf("%s accounts for ₹%.2f across %d transactions (%s).", top.CategoryName, float64(top.TotalPaise)/100.0, top.TxCount, dateRange),
			Category:    top.CategoryName,
			AmountPaise: top.TotalPaise,
			DateRange:   dateRange,
			Action:      fmt.Sprintf("Trimming %s by 20%% frees ₹%d/month.", top.CategoryName, cut20/100),
		})
	}
	if ps.PrevPeriodSpentPaise > 0 && ps.SpentDeltaPaise > 0 {
		out = append(out, Insight{
			Title:       "Spending Up vs Prior Period",
			Message:     fmt.Sprintf("Spending increased by ₹%d compared with the previous equivalent period.", ps.SpentDeltaPaise/100),
			AmountPaise: ps.SpentDeltaPaise,
			DateRange:   dateRange,
			Action:      "Review your top 2 categories before committing to discretionary purchases.",
		})
	}
	for _, b := range bs.Items {
		if b.Overspent {
			out = append(out, Insight{
				Title:       "Budget Cap Exceeded",
				Message:     fmt.Sprintf("%s is ₹%d over its ₹%d cap.", b.CategoryName, (b.SpentPaise-b.AllocatedCapPaise)/100, b.AllocatedCapPaise/100),
				Category:    b.CategoryName,
				AmountPaise: b.SpentPaise - b.AllocatedCapPaise,
				DateRange:   b.Period,
				Action:      "Pause non-essential spends in this category for the rest of the month.",
			})
		} else if b.DriftAlert {
			out = append(out, Insight{
				Title:       "Budget Pace Drift",
				Message:     fmt.Sprintf("At current burn rate, %s is projected to hit ₹%d vs ₹%d cap.", b.CategoryName, b.ProjectedSpendPaise/100, b.AllocatedCapPaise/100),
				Category:    b.CategoryName,
				AmountPaise: b.ProjectedSpendPaise - b.AllocatedCapPaise,
				DateRange:   b.Period,
				Action:      fmt.Sprintf("Keep daily spend under ₹%d to stay on track.", b.RemainingDailyAllowPaise/100),
			})
		}
	}
	if len(out) == 0 {
		out = append(out, Insight{
			Title:       "Ready for Insights",
			Message:     "Log a few expenses via voice or text to unlock data-grounded spending insights.",
			AmountPaise: 0,
			DateRange:   dateRange,
			Action:      "Try saying: 'Aaj lunch mein 150 aur metro mein 60 kharch hue'.",
		})
	}
	return out, nil
}

func (s *Service) CheckAffordability(ctx context.Context, userID string, in AffordabilityInput, now time.Time) (AffordabilityResult, error) {
	if in.AmountPaise <= 0 {
		return AffordabilityResult{}, ErrInvalidAmount
	}
	sts, err := s.SafeToSpend(ctx, userID, now)
	if err != nil {
		return AffordabilityResult{}, err
	}
	res := AffordabilityResult{
		ItemName:                 strings.TrimSpace(in.ItemName),
		AmountPaise:              in.AmountPaise,
		LiquidBalancePaise:       sts.LiquidBalancePaise,
		BudgetRemainingPaise:     sts.TotalBudgetRemainingPaise,
		GoalContributionDuePaise: sts.RequiredGoalMonthlyPaise,
		SafeToSpendPaise:         sts.SafeToSpendPaise,
		RemainingAfterPaise:      sts.SafeToSpendPaise - in.AmountPaise,
		MissingInputs:            sts.MissingInputs,
	}
	if res.ItemName == "" {
		res.ItemName = "purchase"
	}
	if len(sts.MissingInputs) >= 2 {
		res.Verdict = "INSUFFICIENT_DATA"
		res.Explanation = "I do not have enough budget or income data to make a reliable affordability call yet. Missing: " + strings.Join(sts.MissingInputs, ", ") + "."
		return res, nil
	}
	if in.AmountPaise <= sts.SafeToSpendPaise {
		if in.AmountPaise > (sts.SafeToSpendPaise*7)/10 {
			res.Verdict = "TIGHT"
			res.Explanation = fmt.Sprintf("It fits, but it is tight: spending ₹%d on %s leaves ₹%d safe-to-spend for the next %d days.", in.AmountPaise/100, res.ItemName, res.RemainingAfterPaise/100, sts.DaysRemainingInMonth)
		} else {
			res.Verdict = "FITS"
			res.Explanation = fmt.Sprintf("Yes, %s (₹%d) fits within your safe-to-spend of ₹%d, leaving ₹%d.", res.ItemName, in.AmountPaise/100, sts.SafeToSpendPaise/100, res.RemainingAfterPaise/100)
		}
	} else {
		res.Verdict = "EXCEEDS"
		short := in.AmountPaise - sts.SafeToSpendPaise
		res.Explanation = fmt.Sprintf("%s (₹%d) exceeds your current safe-to-spend of ₹%d by ₹%d after accounting for goals/budget.", res.ItemName, in.AmountPaise/100, sts.SafeToSpendPaise/100, short/100)
	}
	return res, nil
}

// SavingsSimulate calculates monthly & annual savings from proposed category cuts
// grounded against actual trailing 30-day ledger spending (F12).
func (s *Service) SavingsSimulate(ctx context.Context, userID string, items []SavingsScenarioItem, now time.Time) (SavingsSimulateResult, error) {
	from := now.AddDate(0, 0, -29).Format("2006-01-02")
	to := now.Format("2006-01-02")
	ps, err := s.PeriodSummary(ctx, userID, from, to)
	if err != nil {
		return SavingsSimulateResult{}, err
	}
	baselineMap := map[string]int64{}
	for _, c := range ps.ByCategory {
		baselineMap[strings.ToLower(c.CategoryName)] = c.TotalPaise
	}

	res := SavingsSimulateResult{
		Items:       make([]SavingsScenarioItem, 0, len(items)),
		Assumptions: "Assumes 30 days and 4 weeks per month, with 0% interest or investment returns. Baseline uses trailing 30-day confirmed expenses.",
	}
	for _, it := range items {
		freq := strings.ToUpper(strings.TrimSpace(it.Frequency))
		var mult int64 = 1
		switch freq {
		case "DAILY":
			mult = 30
		case "WEEKLY":
			mult = 4
		default:
			freq = "MONTHLY"
			mult = 1
		}
		monthly := it.ReductionPaise * mult
		if monthly < 0 {
			monthly = 0
		}
		annual := monthly * 12
		baseline := baselineMap[strings.ToLower(strings.TrimSpace(it.CategoryName))]
		exceeds := baseline > 0 && monthly > baseline
		warn := ""
		if exceeds {
			warn = fmt.Sprintf("Proposed ₹%d/month cut exceeds your trailing 30-day %s spend of ₹%d.", monthly/100, it.CategoryName, baseline/100)
		} else if baseline == 0 {
			warn = fmt.Sprintf("No %s spend recorded in the last 30 days — estimate is hypothetical.", it.CategoryName)
		}
		res.Items = append(res.Items, SavingsScenarioItem{
			CategoryName:         it.CategoryName,
			ReductionPaise:       it.ReductionPaise,
			Frequency:            freq,
			BaselineMonthlyPaise: baseline,
			MonthlySavingPaise:   monthly,
			AnnualSavingPaise:    annual,
			ExceedsBaseline:      exceeds,
			Warning:              warn,
		})
		res.TotalMonthlySavingPaise += monthly
		res.TotalAnnualSavingPaise += annual
	}
	return res, nil
}
