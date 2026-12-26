package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"infimoney/money-backend/internal/auth"
	"infimoney/money-backend/internal/db"
	"infimoney/money-backend/internal/httpapi"
)

func main() {
	dbPath := getenv("MONEY_DB_PATH", "./data/money.db")
	if dbPath != ":memory:" {
		if err := os.MkdirAll("./data", 0o755); err != nil {
			log.Fatalf("create data dir: %v", err)
		}
	}
	addr := getenv("MONEY_API_ADDR", ":8080")

	database, err := db.Open(dbPath)
	if err != nil {
		log.Fatalf("open database: %v", err)
	}
	defer database.Close()

	authenticator := auth.NewFromEnv()
	srv := httpapi.NewServer(database, authenticator)

	// Bootstrap default Indian personal finance categories & accounts for default dev user.
	ctx := context.Background()
	if err := srv.Accounts.EnsureDefaults(ctx, auth.DefaultDevUserID); err != nil {
		log.Printf("warn: ensure default accounts: %v", err)
	}
	if err := srv.Categories.EnsureDefaults(ctx, auth.DefaultDevUserID); err != nil {
		log.Printf("warn: ensure default categories: %v", err)
	}

	httpServer := &http.Server{
		Addr:         addr,
		Handler:      srv.Router(),
		ReadTimeout:  15 * time.Second,
		WriteTimeout: 30 * time.Second,
		IdleTimeout:  60 * time.Second,
	}

	go func() {
		log.Printf("money-backend REST API listening on %s (db=%s)", addr, dbPath)
		if err := httpServer.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("http server: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = httpServer.Shutdown(shutdownCtx)
}

func getenv(k, fallback string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return fallback
}
