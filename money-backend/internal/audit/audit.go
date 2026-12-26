package audit

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"

	"github.com/google/uuid"
	"infimoney/money-backend/internal/db"
)

const (
	ActorUser     = "USER"
	ActorMCPAgent = "MCP_AGENT"
)

type Entry struct {
	ID          string          `json:"id"`
	UserID      string          `json:"user_id"`
	ActorType   string          `json:"actor_type"`
	ToolOrRoute string          `json:"tool_or_route"`
	TraceID     string          `json:"trace_id"`
	Payload     json.RawMessage `json:"payload"`
	CreatedAt   string          `json:"created_at"`
}

type Service struct {
	db *db.DB
}

func NewService(d *db.DB) *Service {
	return &Service{db: d}
}

// RecordTx writes an immutable audit log entry inside an existing transaction.
func RecordTx(ctx context.Context, tx *sql.Tx, userID, actorType, toolOrRoute, traceID string, payload any) error {
	if actorType != ActorUser && actorType != ActorMCPAgent {
		actorType = ActorUser
	}
	if traceID == "" {
		traceID = uuid.NewString()
	}
	raw, err := json.Marshal(payload)
	if err != nil {
		raw = []byte(`{}`)
	}
	_, err = tx.ExecContext(ctx, `
		INSERT INTO audit_logs (id, user_id, actor_type, tool_or_route, trace_id, payload_json, created_at)
		VALUES (?, ?, ?, ?, ?, ?, ?)
	`, "aud_"+uuid.NewString()[:12], userID, actorType, toolOrRoute, traceID, string(raw), db.NowUTC())
	return err
}

// Record writes an immutable audit log entry in its own serialized transaction.
func (s *Service) Record(ctx context.Context, userID, actorType, toolOrRoute, traceID string, payload any) error {
	return s.db.WithTx(ctx, func(tx *sql.Tx) error {
		return RecordTx(ctx, tx, userID, actorType, toolOrRoute, traceID, payload)
	})
}

// List returns recent audit log entries for userID.
func (s *Service) List(ctx context.Context, userID string, limit int) ([]Entry, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT id, user_id, actor_type, tool_or_route, trace_id, payload_json, created_at
		FROM audit_logs
		WHERE user_id = ?
		ORDER BY created_at DESC
		LIMIT ?
	`, userID, limit)
	if err != nil {
		return nil, fmt.Errorf("list audit logs: %w", err)
	}
	defer rows.Close()

	entries := make([]Entry, 0)
	for rows.Next() {
		var e Entry
		var payload string
		if err := rows.Scan(&e.ID, &e.UserID, &e.ActorType, &e.ToolOrRoute, &e.TraceID, &payload, &e.CreatedAt); err != nil {
			return nil, err
		}
		e.Payload = json.RawMessage(payload)
		entries = append(entries, e)
	}
	return entries, rows.Err()
}
