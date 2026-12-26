package categories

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
	ErrInvalidKind = errors.New("category kind must be one of EXPENSE, INCOME, ASSET")
	ErrEmptyName   = errors.New("category name is required")
	ErrNotFound    = errors.New("category not found")
)

var validKinds = map[string]bool{
	"EXPENSE": true,
	"INCOME":  true,
	"ASSET":   true,
}

type Category struct {
	ID        string  `json:"id"`
	UserID    string  `json:"user_id"`
	Name      string  `json:"name"`
	Kind      string  `json:"kind"`
	ParentID  *string `json:"parent_id,omitempty"`
	CreatedAt string  `json:"created_at"`
}

type CreateInput struct {
	Name     string  `json:"name"`
	Kind     string  `json:"kind"`
	ParentID *string `json:"parent_id,omitempty"`
}

type Service struct {
	db *db.DB
}

func NewService(d *db.DB) *Service {
	return &Service{db: d}
}

func (s *Service) Create(ctx context.Context, userID string, in CreateInput) (Category, error) {
	name := strings.TrimSpace(in.Name)
	if name == "" {
		return Category{}, ErrEmptyName
	}
	kind := strings.ToUpper(strings.TrimSpace(in.Kind))
	if !validKinds[kind] {
		return Category{}, ErrInvalidKind
	}
	var parentID *string
	if in.ParentID != nil && strings.TrimSpace(*in.ParentID) != "" {
		p := strings.TrimSpace(*in.ParentID)
		parentID = &p
	}

	cat := Category{
		ID:        "cat_" + uuid.NewString()[:12],
		UserID:    userID,
		Name:      name,
		Kind:      kind,
		ParentID:  parentID,
		CreatedAt: db.NowUTC(),
	}

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		_, err := tx.ExecContext(ctx, `
			INSERT INTO categories (id, user_id, name, kind, parent_id, created_at)
			VALUES (?, ?, ?, ?, ?, ?)
		`, cat.ID, cat.UserID, cat.Name, cat.Kind, cat.ParentID, cat.CreatedAt)
		return err
	})
	if err != nil {
		return Category{}, fmt.Errorf("create category: %w", err)
	}
	return cat, nil
}

func (s *Service) List(ctx context.Context, userID string) ([]Category, error) {
	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT id, user_id, name, kind, parent_id, created_at
		FROM categories
		WHERE user_id = ?
		ORDER BY kind ASC, name ASC
	`, userID)
	if err != nil {
		return nil, fmt.Errorf("list categories: %w", err)
	}
	defer rows.Close()

	out := make([]Category, 0)
	for rows.Next() {
		var c Category
		var parent sql.NullString
		if err := rows.Scan(&c.ID, &c.UserID, &c.Name, &c.Kind, &parent, &c.CreatedAt); err != nil {
			return nil, err
		}
		if parent.Valid {
			p := parent.String
			c.ParentID = &p
		}
		out = append(out, c)
	}
	return out, rows.Err()
}

func (s *Service) FindByName(ctx context.Context, userID, name string) (Category, error) {
	list, err := s.List(ctx, userID)
	if err != nil {
		return Category{}, err
	}
	target := strings.ToLower(strings.TrimSpace(name))
	for _, c := range list {
		if strings.ToLower(c.Name) == target {
			return c, nil
		}
	}
	return Category{}, ErrNotFound
}

func (s *Service) EnsureDefaults(ctx context.Context, userID string) error {
	existing, err := s.List(ctx, userID)
	if err != nil {
		return err
	}
	if len(existing) > 0 {
		return nil
	}
	defaults := []CreateInput{
		{Name: "Food", Kind: "EXPENSE"},
		{Name: "Snacks", Kind: "EXPENSE"},
		{Name: "Food Delivery", Kind: "EXPENSE"},
		{Name: "Transport", Kind: "EXPENSE"},
		{Name: "Groceries", Kind: "EXPENSE"},
		{Name: "Shopping", Kind: "EXPENSE"},
		{Name: "Utilities", Kind: "EXPENSE"},
		{Name: "Subscriptions", Kind: "EXPENSE"},
		{Name: "Entertainment", Kind: "EXPENSE"},
		{Name: "Health", Kind: "EXPENSE"},
		{Name: "Other", Kind: "EXPENSE"},
		{Name: "Salary", Kind: "INCOME"},
		{Name: "Freelance", Kind: "INCOME"},
		{Name: "Allowance", Kind: "INCOME"},
		{Name: "Mutual Funds", Kind: "ASSET"},
		{Name: "Gold", Kind: "ASSET"},
		{Name: "Stocks", Kind: "ASSET"},
	}
	for _, d := range defaults {
		if _, err := s.Create(ctx, userID, d); err != nil {
			return err
		}
	}
	return nil
}
