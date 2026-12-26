package accounts

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"

	"github.com/google/uuid"
	"infimoney/money-backend/internal/db"
)

var (
	ErrInvalidType = errors.New("account type must be one of CASH, BANK, UPI, INVESTMENT, VIRTUAL_GOAL")
	ErrEmptyName   = errors.New("account name is required")
	ErrNotFound    = errors.New("account not found")
)

var validTypes = map[string]bool{
	"CASH":         true,
	"BANK":         true,
	"UPI":          true,
	"INVESTMENT":   true,
	"VIRTUAL_GOAL": true,
}

type Account struct {
	ID           string `json:"id"`
	UserID       string `json:"user_id"`
	Name         string `json:"name"`
	Type         string `json:"type"`
	Currency     string `json:"currency"`
	IsActive     bool   `json:"is_active"`
	BalancePaise int64  `json:"balance_paise"`
	CreatedAt    string `json:"created_at"`
	UpdatedAt    string `json:"updated_at"`
}

type CreateInput struct {
	Name     string `json:"name"`
	Type     string `json:"type"`
	Currency string `json:"currency"`
}

type Service struct {
	db *db.DB
}

func NewService(d *db.DB) *Service {
	return &Service{db: d}
}

func (s *Service) Create(ctx context.Context, userID string, in CreateInput) (Account, error) {
	name := strings.TrimSpace(in.Name)
	if name == "" {
		return Account{}, ErrEmptyName
	}
	accType := strings.ToUpper(strings.TrimSpace(in.Type))
	if !validTypes[accType] {
		return Account{}, ErrInvalidType
	}
	currency := strings.ToUpper(strings.TrimSpace(in.Currency))
	if currency == "" {
		currency = "INR"
	}

	now := db.NowUTC()
	acc := Account{
		ID:        "acc_" + uuid.NewString()[:12],
		UserID:    userID,
		Name:      name,
		Type:      accType,
		Currency:  currency,
		IsActive:  true,
		CreatedAt: now,
		UpdatedAt: now,
	}

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		_, err := tx.ExecContext(ctx, `
			INSERT INTO accounts (id, user_id, name, type, currency, is_active, created_at, updated_at)
			VALUES (?, ?, ?, ?, ?, 1, ?, ?)
		`, acc.ID, acc.UserID, acc.Name, acc.Type, acc.Currency, acc.CreatedAt, acc.UpdatedAt)
		return err
	})
	if err != nil {
		return Account{}, fmt.Errorf("create account: %w", err)
	}
	return acc, nil
}

// List returns all accounts with net integer-paise balance computed from non-reversed transactions.
func (s *Service) List(ctx context.Context, userID string, updatedSince string) ([]Account, error) {
	query := `
		SELECT a.id, a.user_id, a.name, a.type, a.currency, a.is_active, a.created_at, a.updated_at,
		       COALESCE((
		           SELECT SUM(
		               CASE
		                   WHEN t.tx_type IN ('INCOME', 'SELL_ASSET') THEN t.total_amount_paise
		                   WHEN t.tx_type IN ('EXPENSE', 'BUY_ASSET') THEN -t.total_amount_paise
		                   ELSE 0
		               END
		           )
		           FROM transactions t
		           WHERE t.account_id = a.id
		             AND t.user_id = a.user_id
		             AND t.tx_type != 'REVERSAL'
		             AND NOT EXISTS (
		                 SELECT 1 FROM transactions r
		                 WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL'
		             )
		       ), 0) AS balance_paise
		FROM accounts a
		WHERE a.user_id = ?
	`
	args := []any{userID}
	if updatedSince != "" {
		query += ` AND a.updated_at > ?`
		args = append(args, updatedSince)
	}
	query += ` ORDER BY a.created_at ASC`

	rows, err := s.db.SQL.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, fmt.Errorf("list accounts: %w", err)
	}
	defer rows.Close()

	out := make([]Account, 0)
	for rows.Next() {
		var a Account
		var active int
		if err := rows.Scan(&a.ID, &a.UserID, &a.Name, &a.Type, &a.Currency, &active, &a.CreatedAt, &a.UpdatedAt, &a.BalancePaise); err != nil {
			return nil, err
		}
		a.IsActive = active == 1
		out = append(out, a)
	}
	return out, rows.Err()
}

func (s *Service) Get(ctx context.Context, userID, id string) (Account, error) {
	list, err := s.List(ctx, userID, "")
	if err != nil {
		return Account{}, err
	}
	for _, a := range list {
		if a.ID == id {
			return a, nil
		}
	}
	return Account{}, ErrNotFound
}

func (s *Service) EnsureDefaults(ctx context.Context, userID string) error {
	existing, err := s.List(ctx, userID, "")
	if err != nil {
		return err
	}
	if len(existing) > 0 {
		return nil
	}
	defaults := []CreateInput{
		{Name: "UPI Wallet", Type: "UPI", Currency: "INR"},
		{Name: "Bank Account", Type: "BANK", Currency: "INR"},
		{Name: "Cash", Type: "CASH", Currency: "INR"},
		{Name: "Investments", Type: "INVESTMENT", Currency: "INR"},
		{Name: "Savings Bucket", Type: "VIRTUAL_GOAL", Currency: "INR"},
	}
	for _, d := range defaults {
		if _, err := s.Create(ctx, userID, d); err != nil {
			return err
		}
	}
	return nil
}
