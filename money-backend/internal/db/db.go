package db

import (
	"context"
	"database/sql"
	"fmt"
	"sync"
	"time"

	"infimoney/money-backend/migrations"
	_ "modernc.org/sqlite"
)

// DB wraps a SQLite *sql.DB with single-writer serialization and WAL safety.
type DB struct {
	SQL     *sql.DB
	writeMu sync.Mutex
}

// Open opens (or creates) a SQLite database at path with WAL mode, foreign keys,
// busy timeout, and applies all embedded migrations.
func Open(path string) (*DB, error) {
	dsn := fmt.Sprintf("file:%s?_pragma=journal_mode(WAL)&_pragma=foreign_keys(ON)&_pragma=busy_timeout(5000)&_pragma=synchronous(NORMAL)", path)
	if path == ":memory:" {
		dsn = "file::memory:?cache=shared&_pragma=foreign_keys(ON)&_pragma=busy_timeout(5000)"
	}

	sqlDB, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, fmt.Errorf("open sqlite: %w", err)
	}
	// SQLite allows one writer at a time; keep connection pool tightly bounded.
	sqlDB.SetMaxOpenConns(1)
	sqlDB.SetMaxIdleConns(1)

	pragmas := []string{
		"PRAGMA foreign_keys = ON;",
		"PRAGMA busy_timeout = 5000;",
	}
	if path != ":memory:" {
		pragmas = append([]string{"PRAGMA journal_mode = WAL;", "PRAGMA synchronous = NORMAL;"}, pragmas...)
	}
	for _, p := range pragmas {
		if _, err := sqlDB.Exec(p); err != nil {
			_ = sqlDB.Close()
			return nil, fmt.Errorf("exec %s: %w", p, err)
		}
	}

	d := &DB{SQL: sqlDB}
	if err := d.Migrate(context.Background()); err != nil {
		_ = sqlDB.Close()
		return nil, fmt.Errorf("migrate: %w", err)
	}
	return d, nil
}

// Close closes the underlying database connection.
func (d *DB) Close() error {
	return d.SQL.Close()
}

// Migrate applies embedded SQL migrations idempotently.
func (d *DB) Migrate(ctx context.Context) error {
	d.writeMu.Lock()
	defer d.writeMu.Unlock()

	if _, err := d.SQL.ExecContext(ctx, `
		CREATE TABLE IF NOT EXISTS schema_migrations (
			version INTEGER PRIMARY KEY,
			applied_at TEXT NOT NULL
		);
	`); err != nil {
		return err
	}

	var count int
	if err := d.SQL.QueryRowContext(ctx, `SELECT COUNT(*) FROM schema_migrations WHERE version = 1`).Scan(&count); err != nil {
		return err
	}
	if count > 0 {
		return nil
	}

	raw, err := migrations.FS.ReadFile("001_init.sql")
	if err != nil {
		return err
	}

	tx, err := d.SQL.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx, string(raw)); err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("apply 001_init.sql: %w", err)
	}
	if _, err := tx.ExecContext(ctx, `INSERT INTO schema_migrations (version, applied_at) VALUES (1, ?)`, NowUTC()); err != nil {
		_ = tx.Rollback()
		return err
	}
	return tx.Commit()
}

// WithTx executes fn inside a serialized SQLite write transaction.
func (d *DB) WithTx(ctx context.Context, fn func(tx *sql.Tx) error) error {
	d.writeMu.Lock()
	defer d.writeMu.Unlock()

	tx, err := d.SQL.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	if err := fn(tx); err != nil {
		_ = tx.Rollback()
		return err
	}
	return tx.Commit()
}

// NowUTC returns current UTC time formatted as RFC3339Nano.
func NowUTC() string {
	return time.Now().UTC().Format(time.RFC3339Nano)
}
