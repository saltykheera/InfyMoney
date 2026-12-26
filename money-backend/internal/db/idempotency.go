package db

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
)

var ErrIdempotencyConflict = errors.New("idempotency key reused with a different request payload")

type IdempotencyRecord struct {
	Key          string
	UserID       string
	Method       string
	Path         string
	RequestHash  string
	StatusCode   int
	ResponseBody string
	CreatedAt    string
}

func HashRequest(body []byte) string {
	sum := sha256.Sum256(body)
	return hex.EncodeToString(sum[:])
}

func LookupIdempotency(ctx context.Context, q interface {
	QueryRowContext(context.Context, string, ...any) *sql.Row
}, key, userID, method, path, reqHash string) (*IdempotencyRecord, error) {
	if key == "" {
		return nil, nil
	}
	var rec IdempotencyRecord
	err := q.QueryRowContext(ctx, `
		SELECT key, user_id, method, path, request_hash, status_code, response_body, created_at
		FROM idempotency_records
		WHERE key = ?
	`, key).Scan(&rec.Key, &rec.UserID, &rec.Method, &rec.Path, &rec.RequestHash, &rec.StatusCode, &rec.ResponseBody, &rec.CreatedAt)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("lookup idempotency: %w", err)
	}
	if rec.UserID != userID || rec.Method != method || rec.Path != path || rec.RequestHash != reqHash {
		return nil, ErrIdempotencyConflict
	}
	return &rec, nil
}

func SaveIdempotencyTx(ctx context.Context, tx *sql.Tx, key, userID, method, path, reqHash string, statusCode int, responseBody []byte) error {
	if key == "" {
		return nil
	}
	_, err := tx.ExecContext(ctx, `
		INSERT INTO idempotency_records (key, user_id, method, path, request_hash, status_code, response_body, created_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)
	`, key, userID, method, path, reqHash, statusCode, string(responseBody), NowUTC())
	return err
}
