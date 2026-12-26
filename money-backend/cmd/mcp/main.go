package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"time"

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

type jsonRPCRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      any             `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

type jsonRPCResponse struct {
	JSONRPC string    `json:"jsonrpc"`
	ID      any       `json:"id,omitempty"`
	Result  any       `json:"result,omitempty"`
	Error   *rpcError `json:"error,omitempty"`
}

type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

type mcpServer struct {
	accounts   *accounts.Service
	categories *categories.Service
	ledger     *ledger.Service
	budgets    *budgets.Service
	goals      *goals.Service
	audit      *audit.Service
	auth       *auth.Authenticator
}

func main() {
	dbPath := getenv("MONEY_DB_PATH", "./data/money.db")
	if dbPath != ":memory:" {
		_ = os.MkdirAll("./data", 0o755)
	}
	addr := getenv("MONEY_MCP_ADDR", ":8090")

	database, err := db.Open(dbPath)
	if err != nil {
		log.Fatalf("open database: %v", err)
	}
	defer database.Close()

	acc := accounts.NewService(database)
	cat := categories.NewService(database)
	bud := budgets.NewService(database)
	g := goals.NewService(database)
	led := ledger.NewService(database, acc, bud, g)
	aud := audit.NewService(database)

	s := &mcpServer{
		accounts:   acc,
		categories: cat,
		ledger:     led,
		budgets:    bud,
		goals:      g,
		audit:      aud,
		auth:       auth.NewFromEnv(),
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"status": "ok", "service": "money-mcp"})
	})
	mux.Handle("/mcp", s.auth.Middleware(http.HandlerFunc(s.handleMCP)))

	log.Printf("money-backend MCP server (Streamable HTTP) listening on %s/mcp (db=%s)", addr, dbPath)
	if err := http.ListenAndServe(addr, mux); err != nil {
		log.Fatalf("mcp server: %v", err)
	}
}

func (s *mcpServer) handleMCP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, jsonRPCResponse{JSONRPC: "2.0", Error: &rpcError{Code: -32600, Message: "use POST"}})
		return
	}
	var req jsonRPCRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, jsonRPCResponse{JSONRPC: "2.0", Error: &rpcError{Code: -32700, Message: "parse error"}})
		return
	}
	ctx := r.Context()
	userID := auth.UserID(ctx)
	traceID := r.Header.Get("X-Trace-Id")
	if traceID == "" {
		traceID = "mcp_" + uuid.NewString()[:12]
	}

	switch req.Method {
	case "initialize":
		writeJSON(w, http.StatusOK, jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]any{
				"protocolVersion": "2025-03-26",
				"serverInfo":      map[string]any{"name": "paisa-money-mcp", "version": "1.0.0"},
				"capabilities":    map[string]any{"tools": map[string]any{}},
			},
		})
	case "notifications/initialized":
		w.WriteHeader(http.StatusAccepted)
	case "tools/list":
		writeJSON(w, http.StatusOK, jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result:  map[string]any{"tools": toolDefinitions()},
		})
	case "tools/call":
		var p struct {
			Name      string          `json:"name"`
			Arguments json.RawMessage `json:"arguments"`
		}
		if err := json.Unmarshal(req.Params, &p); err != nil {
			writeJSON(w, http.StatusOK, jsonRPCResponse{JSONRPC: "2.0", ID: req.ID, Error: &rpcError{Code: -32602, Message: "invalid params"}})
			return
		}
		out, err := s.callTool(ctx, userID, traceID, p.Name, p.Arguments)
		if err != nil {
			writeJSON(w, http.StatusOK, jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Result: map[string]any{
					"isError": true,
					"content": []map[string]any{{"type": "text", "text": err.Error()}},
				},
			})
			return
		}
		txt, _ := json.Marshal(out)
		writeJSON(w, http.StatusOK, jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]any{
				"content": []map[string]any{{"type": "text", "text": string(txt)}},
				"data":    out,
			},
		})
	default:
		writeJSON(w, http.StatusOK, jsonRPCResponse{JSONRPC: "2.0", ID: req.ID, Error: &rpcError{Code: -32601, Message: "method not found"}})
	}
}

func (s *mcpServer) callTool(ctx context.Context, userID, traceID, name string, rawArgs json.RawMessage) (any, error) {
	// Always record MCP_AGENT audit entry per tool call.
	var argMap any
	_ = json.Unmarshal(rawArgs, &argMap)
	_ = s.audit.Record(ctx, userID, audit.ActorMCPAgent, "mcp."+name, traceID, map[string]any{
		"arguments": argMap,
	})

	now := time.Now().UTC()
	switch name {
	case "get_daily_summary":
		var args struct {
			Date string `json:"date"`
		}
		_ = json.Unmarshal(rawArgs, &args)
		return s.ledger.DailySummary(ctx, userID, args.Date)

	case "search_transactions":
		var args struct {
			From       string `json:"from"`
			To         string `json:"to"`
			TxType     string `json:"tx_type"`
			CategoryID string `json:"category_id"`
			Q          string `json:"q"`
			Limit      int    `json:"limit"`
		}
		_ = json.Unmarshal(rawArgs, &args)
		return s.ledger.List(ctx, userID, ledger.Filter{
			From:       args.From,
			To:         args.To,
			TxType:     args.TxType,
			CategoryID: args.CategoryID,
			Query:      args.Q,
			Limit:      args.Limit,
		})

	case "get_budget_status":
		var args struct {
			Period string `json:"period"`
		}
		_ = json.Unmarshal(rawArgs, &args)
		return s.budgets.Status(ctx, userID, args.Period, now)

	case "get_safe_to_spend":
		return s.ledger.SafeToSpend(ctx, userID, now)

	case "simulate_savings_goal":
		var args goals.SimulateInput
		if err := json.Unmarshal(rawArgs, &args); err != nil {
			return nil, err
		}
		return goals.Simulate(args, now)

	case "log_transaction":
		var args struct {
			ledger.CreateInput
			Confirm bool `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &args); err != nil {
			return nil, err
		}
		args.DryRun = !args.Confirm
		return s.ledger.Create(ctx, userID, audit.ActorMCPAgent, traceID, args.CreateInput)

	case "allocate_to_goal":
		var args struct {
			GoalID      string `json:"goal_id"`
			AmountPaise int64  `json:"amount_paise"`
			Confirm     bool   `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &args); err != nil {
			return nil, err
		}
		return s.goals.Allocate(ctx, userID, audit.ActorMCPAgent, traceID, args.GoalID, goals.AllocateInput{
			AmountPaise: args.AmountPaise,
			DryRun:      !args.Confirm,
		})

	case "close_budget_cycle":
		var args struct {
			Period   string `json:"period"`
			BudgetID string `json:"budget_id"`
			Confirm  bool   `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &args); err != nil {
			return nil, err
		}
		return s.budgets.CloseCycle(ctx, userID, audit.ActorMCPAgent, traceID, budgets.CloseCycleInput{
			Period:   args.Period,
			BudgetID: args.BudgetID,
			DryRun:   !args.Confirm,
		})

	default:
		return nil, fmt.Errorf("unknown tool: %s", name)
	}
}

func toolDefinitions() []map[string]any {
	return []map[string]any{
		{"name": "get_daily_summary", "description": "Get totals spent, earned, bought, sold, net cashflow and item breakdown for a date (YYYY-MM-DD).", "inputSchema": map[string]any{"type": "object", "properties": map[string]any{"date": map[string]any{"type": "string"}}}},
		{"name": "search_transactions", "description": "Search and filter ledger transactions.", "inputSchema": map[string]any{"type": "object", "properties": map[string]any{"from": map[string]any{"type": "string"}, "to": map[string]any{"type": "string"}, "tx_type": map[string]any{"type": "string"}, "category_id": map[string]any{"type": "string"}, "q": map[string]any{"type": "string"}, "limit": map[string]any{"type": "integer"}}}},
		{"name": "get_budget_status", "description": "Get budget caps, spend, burn rate, daily allowance, and drift alerts for YYYY-MM.", "inputSchema": map[string]any{"type": "object", "properties": map[string]any{"period": map[string]any{"type": "string"}}}},
		{"name": "get_safe_to_spend", "description": "Compute safe-to-spend from active balances, budget caps, and goal contributions.", "inputSchema": map[string]any{"type": "object", "properties": map[string]any{}}},
		{"name": "simulate_savings_goal", "description": "Stateless sinking-fund calculation for a savings goal.", "inputSchema": map[string]any{"type": "object", "required": []string{"target_amount_paise"}, "properties": map[string]any{"target_amount_paise": map[string]any{"type": "integer"}, "current_amount_paise": map[string]any{"type": "integer"}, "target_date": map[string]any{"type": "string"}, "planned_monthly_paise": map[string]any{"type": "integer"}, "expected_apr_bps": map[string]any{"type": "integer"}, "cadence": map[string]any{"type": "string"}, "missed_periods": map[string]any{"type": "integer"}}}},
		{"name": "log_transaction", "description": "Log a transaction with integer paise. Defaults to confirm=false (dry-run preview).", "inputSchema": map[string]any{"type": "object", "required": []string{"tx_type", "account_id", "total_amount_paise"}, "properties": map[string]any{"tx_type": map[string]any{"type": "string"}, "account_id": map[string]any{"type": "string"}, "category_id": map[string]any{"type": "string"}, "counterparty": map[string]any{"type": "string"}, "total_amount_paise": map[string]any{"type": "integer"}, "occurred_at": map[string]any{"type": "string"}, "note": map[string]any{"type": "string"}, "confirm": map[string]any{"type": "boolean", "default": false}}}},
		{"name": "allocate_to_goal", "description": "Allocate paise to a savings goal. Defaults to confirm=false (dry-run preview).", "inputSchema": map[string]any{"type": "object", "required": []string{"goal_id", "amount_paise"}, "properties": map[string]any{"goal_id": map[string]any{"type": "string"}, "amount_paise": map[string]any{"type": "integer"}, "confirm": map[string]any{"type": "boolean", "default": false}}}},
		{"name": "close_budget_cycle", "description": "Idempotently close a budget cycle and apply rollover/sweep. Defaults to confirm=false (dry-run preview).", "inputSchema": map[string]any{"type": "object", "properties": map[string]any{"period": map[string]any{"type": "string"}, "budget_id": map[string]any{"type": "string"}, "confirm": map[string]any{"type": "boolean", "default": false}}}},
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func getenv(k, fallback string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return fallback
}
