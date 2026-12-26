package httpapi

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/go-chi/chi/v5/middleware"
	"github.com/google/uuid"

	"infimoney/money-backend/internal/accounts"
	"infimoney/money-backend/internal/audit"
	"infimoney/money-backend/internal/auth"
	"infimoney/money-backend/internal/budgets"
	"infimoney/money-backend/internal/categories"
	"infimoney/money-backend/internal/db"
	"infimoney/money-backend/internal/goals"
	"infimoney/money-backend/internal/ledger"
)

type Server struct {
	DB         *db.DB
	Auth       *auth.Authenticator
	Accounts   *accounts.Service
	Categories *categories.Service
	Ledger     *ledger.Service
	Budgets    *budgets.Service
	Goals      *goals.Service
	Audit      *audit.Service
}

func NewServer(d *db.DB, a *auth.Authenticator) *Server {
	acc := accounts.NewService(d)
	cat := categories.NewService(d)
	bud := budgets.NewService(d)
	g := goals.NewService(d)
	led := ledger.NewService(d, acc, bud, g)
	aud := audit.NewService(d)
	return &Server{
		DB:         d,
		Auth:       a,
		Accounts:   acc,
		Categories: cat,
		Ledger:     led,
		Budgets:    bud,
		Goals:      g,
		Audit:      aud,
	}
}

func (s *Server) Router() http.Handler {
	r := chi.NewRouter()
	r.Use(middleware.Recoverer)
	r.Use(corsMiddleware)
	r.Use(traceMiddleware)

	r.Get("/healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"status": "ok", "service": "money-backend"})
	})

	r.Route("/v1", func(r chi.Router) {
		r.Use(s.Auth.Middleware)

		// Accounts
		r.Post("/accounts", s.handleCreateAccount)
		r.Get("/accounts", s.handleListAccounts)

		// Categories
		r.Post("/categories", s.handleCreateCategory)
		r.Get("/categories", s.handleListCategories)

		// Transactions & Ledger
		r.Post("/transactions", s.handleCreateTransaction)
		r.Get("/transactions", s.handleListTransactions)
		r.Post("/transactions/{id}/reverse", s.handleReverseTransaction)

		// Summaries & Insights
		r.Get("/summary/daily", s.handleDailySummary)
		r.Get("/summary/period", s.handlePeriodSummary)
		r.Get("/insights", s.handleInsights)
		r.Post("/affordability/check", s.handleAffordability)
		r.Post("/savings/simulate", s.handleSavingsSimulate)

		// Budgets
		r.Post("/budgets", s.handleCreateBudget)
		r.Get("/budgets/status", s.handleBudgetStatus)
		r.Post("/budgets/close-cycle", s.handleCloseBudgetCycle)

		// Savings Goals
		r.Post("/goals", s.handleCreateGoal)
		r.Get("/goals", s.handleListGoals)
		r.Post("/goals/{id}/allocate", s.handleAllocateGoal)
		r.Post("/goals/simulate", s.handleSimulateGoal)

		// Safe-to-Spend & Audit
		r.Get("/safe-to-spend", s.handleSafeToSpend)
		r.Get("/audit", s.handleListAudit)
	})

	return r
}

func corsMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Content-Type, Authorization, Idempotency-Key, X-Trace-Id")
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func traceMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		tid := strings.TrimSpace(r.Header.Get("X-Trace-Id"))
		if tid == "" {
			tid = "tr_" + uuid.NewString()[:12]
		}
		w.Header().Set("X-Trace-Id", tid)
		next.ServeHTTP(w, r.WithContext(auth.WithTraceID(r.Context(), tid)))
	})
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func writeError(w http.ResponseWriter, code int, errCode, msg string) {
	writeJSON(w, code, map[string]any{
		"error": map[string]any{
			"code":    errCode,
			"message": msg,
		},
	})
}

func readBody(r *http.Request) ([]byte, error) {
	defer r.Body.Close()
	return io.ReadAll(io.LimitReader(r.Body, 4<<20))
}

func (s *Server) checkIdempotency(r *http.Request, userID, bodyKey string, rawBody []byte) (string, string, *db.IdempotencyRecord, error) {
	key := strings.TrimSpace(r.Header.Get("Idempotency-Key"))
	if key == "" {
		key = strings.TrimSpace(bodyKey)
	}
	reqHash := db.HashRequest(rawBody)
	if key == "" {
		return "", reqHash, nil, nil
	}
	rec, err := db.LookupIdempotency(r.Context(), s.DB.SQL, key, userID, r.Method, r.URL.Path, reqHash)
	return key, reqHash, rec, err
}

func (s *Server) writeAndRecordIdem(r *http.Request, key, userID, reqHash string, code int, payload any) []byte {
	var buf bytes.Buffer
	_ = json.NewEncoder(&buf).Encode(payload)
	b := buf.Bytes()
	if key != "" {
		_ = s.DB.WithTx(r.Context(), func(tx *sql.Tx) error {
			return db.SaveIdempotencyTx(r.Context(), tx, key, userID, r.Method, r.URL.Path, reqHash, code, b)
		})
	}
	return b
}

func (s *Server) handleCreateAccount(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		accounts.CreateInput
		IdempotencyKey string `json:"idempotency_key"`
		DryRun         bool   `json:"dry_run"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, map[string]any{"dry_run": true, "account": in.CreateInput})
		return
	}
	acc, err := s.Accounts.Create(r.Context(), userID, in.CreateInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, acc)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}



func (s *Server) handleListAccounts(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	if r.URL.Query().Get("bootstrap") == "true" {
		_ = s.Accounts.EnsureDefaults(r.Context(), userID)
		_ = s.Categories.EnsureDefaults(r.Context(), userID)
	}
	list, err := s.Accounts.List(r.Context(), userID, r.URL.Query().Get("updated_since"))
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"accounts": list})
}

func (s *Server) handleCreateCategory(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		categories.CreateInput
		IdempotencyKey string `json:"idempotency_key"`
		DryRun         bool   `json:"dry_run"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, map[string]any{"dry_run": true, "category": in.CreateInput})
		return
	}
	cat, err := s.Categories.Create(r.Context(), userID, in.CreateInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, cat)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}

func (s *Server) handleListCategories(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	list, err := s.Categories.List(r.Context(), userID)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"categories": list})
}

func (s *Server) handleCreateTransaction(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in ledger.CreateInput
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	if key != "" {
		in.IdempotencyKey = key
	}

	res, err := s.Ledger.Create(r.Context(), userID, auth.ActorType(r.Context()), auth.TraceID(r.Context()), in)
	if errors.Is(err, budgets.ErrHardCapExceeded) {
		writeJSON(w, http.StatusUnprocessableEntity, map[string]any{
			"error": map[string]any{
				"code":    "HARD_BUDGET_CAP_EXCEEDED",
				"message": err.Error(),
			},
			"cap_evaluations": res.CapEvaluations,
			"warnings":        res.Warnings,
		})
		return
	}
	if err != nil {
		writeError(w, http.StatusBadRequest, "TRANSACTION_ERROR", err.Error())
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, res)
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, res)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}

func (s *Server) handleListTransactions(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	q := r.URL.Query()
	limit, _ := strconv.Atoi(q.Get("limit"))
	res, err := s.Ledger.List(r.Context(), userID, ledger.Filter{
		From:         q.Get("from"),
		To:           q.Get("to"),
		TxType:       q.Get("tx_type"),
		CategoryID:   q.Get("category_id"),
		Query:        q.Get("q"),
		UpdatedSince: q.Get("updated_since"),
		Limit:        limit,
		Cursor:       q.Get("cursor"),
	})
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleReverseTransaction(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	txID := chi.URLParam(r, "id")
	raw, _ := readBody(r)
	var in struct {
		Reason         string `json:"reason"`
		IdempotencyKey string `json:"idempotency_key"`
	}
	if len(raw) > 0 {
		_ = json.Unmarshal(raw, &in)
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}

	rev, err := s.Ledger.Reverse(r.Context(), userID, auth.ActorType(r.Context()), auth.TraceID(r.Context()), txID, in.Reason)
	if errors.Is(err, ledger.ErrNotFound) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", err.Error())
		return
	}
	if errors.Is(err, ledger.ErrAlreadyReversed) || errors.Is(err, ledger.ErrCannotReverseRev) {
		writeError(w, http.StatusConflict, "REVERSAL_ERROR", err.Error())
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, rev)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}

func (s *Server) handleDailySummary(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	res, err := s.Ledger.DailySummary(r.Context(), userID, r.URL.Query().Get("date"))
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_DATE", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handlePeriodSummary(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	q := r.URL.Query()
	res, err := s.Ledger.PeriodSummary(r.Context(), userID, q.Get("from"), q.Get("to"))
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_DATE", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleInsights(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	res, err := s.Ledger.Insights(r.Context(), userID, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"insights": res})
}

func (s *Server) handleAffordability(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in ledger.AffordabilityInput
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	res, err := s.Ledger.CheckAffordability(r.Context(), userID, in, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleSavingsSimulate(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		Items []ledger.SavingsScenarioItem `json:"items"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	res, err := s.Ledger.SavingsSimulate(r.Context(), userID, in.Items, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleCreateBudget(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		budgets.CreateInput
		IdempotencyKey string `json:"idempotency_key"`
		DryRun         bool   `json:"dry_run"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, map[string]any{"dry_run": true, "budget": in.CreateInput})
		return
	}
	sch, err := s.Budgets.Create(r.Context(), userID, in.CreateInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, sch)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}

func (s *Server) handleBudgetStatus(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	res, err := s.Budgets.Status(r.Context(), userID, r.URL.Query().Get("period"), time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_PERIOD", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleCloseBudgetCycle(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		budgets.CloseCycleInput
		IdempotencyKey string `json:"idempotency_key"`
	}
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &in); err != nil {
			writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
			return
		}
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	res, err := s.Budgets.CloseCycle(r.Context(), userID, auth.ActorType(r.Context()), auth.TraceID(r.Context()), in.CloseCycleInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, "CYCLE_CLOSE_ERROR", err.Error())
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, res)
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusOK, res)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(b)
}

func (s *Server) handleCreateGoal(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		goals.CreateInput
		IdempotencyKey string `json:"idempotency_key"`
		DryRun         bool   `json:"dry_run"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, map[string]any{"dry_run": true, "goal": in.CreateInput})
		return
	}
	g, err := s.Goals.Create(r.Context(), userID, in.CreateInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusCreated, g)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(b)
}

func (s *Server) handleListGoals(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	list, err := s.Goals.List(r.Context(), userID)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"goals": list})
}

func (s *Server) handleAllocateGoal(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	goalID := chi.URLParam(r, "id")
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in struct {
		goals.AllocateInput
		IdempotencyKey string `json:"idempotency_key"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	key, reqHash, existing, err := s.checkIdempotency(r, userID, in.IdempotencyKey, raw)
	if errors.Is(err, db.ErrIdempotencyConflict) {
		writeError(w, http.StatusConflict, "IDEMPOTENCY_CONFLICT", err.Error())
		return
	}
	if existing != nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Idempotent-Replay", "true")
		w.WriteHeader(existing.StatusCode)
		_, _ = w.Write([]byte(existing.ResponseBody))
		return
	}
	res, err := s.Goals.Allocate(r.Context(), userID, auth.ActorType(r.Context()), auth.TraceID(r.Context()), goalID, in.AllocateInput)
	if errors.Is(err, goals.ErrNotFound) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", err.Error())
		return
	}
	if err != nil {
		writeError(w, http.StatusBadRequest, "GOAL_ERROR", err.Error())
		return
	}
	if in.DryRun {
		writeJSON(w, http.StatusOK, res)
		return
	}
	b := s.writeAndRecordIdem(r, key, userID, reqHash, http.StatusOK, res)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(b)
}

func (s *Server) handleSimulateGoal(w http.ResponseWriter, r *http.Request) {
	raw, err := readBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, "BAD_REQUEST", err.Error())
		return
	}
	var in goals.SimulateInput
	if err := json.Unmarshal(raw, &in); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_JSON", err.Error())
		return
	}
	res, err := goals.Simulate(in, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, "VALIDATION_ERROR", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleSafeToSpend(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	res, err := s.Ledger.SafeToSpend(r.Context(), userID, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleListAudit(w http.ResponseWriter, r *http.Request) {
	userID := auth.UserID(r.Context())
	limit, _ := strconv.Atoi(r.URL.Query().Get("limit"))
	list, err := s.Audit.List(r.Context(), userID, limit)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"audit_logs": list})
}
