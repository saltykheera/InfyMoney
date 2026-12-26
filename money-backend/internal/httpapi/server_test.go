package httpapi

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"
	"time"

	"infimoney/money-backend/internal/auth"
	"infimoney/money-backend/internal/db"
	"infimoney/money-backend/internal/goals"
)

func newTestServer(t *testing.T) (*Server, http.Handler, string) {
	t.Helper()
	dbPath := filepath.Join(t.TempDir(), "test.db")
	d, err := db.Open(dbPath)
	if err != nil {
		t.Fatalf("open db: %v", err)
	}
	t.Cleanup(func() { _ = d.Close() })

	token := "test-token"
	a := auth.NewStatic(map[string]string{token: "u1"})
	s := NewServer(d, a)
	return s, s.Router(), token
}

func doJSON(t *testing.T, h http.Handler, method, path, token, idemKey string, body any) *httptest.ResponseRecorder {
	t.Helper()
	var buf bytes.Buffer
	if body != nil {
		if err := json.NewEncoder(&buf).Encode(body); err != nil {
			t.Fatalf("encode body: %v", err)
		}
	}
	req := httptest.NewRequest(method, path, &buf)
	req.Header.Set("Content-Type", "application/json")
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	if idemKey != "" {
		req.Header.Set("Idempotency-Key", idemKey)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestIntegerPaiseLineItemsAndReversal(t *testing.T) {
	_, h, tok := newTestServer(t)

	accRec := doJSON(t, h, "POST", "/v1/accounts", tok, "", map[string]any{"name": "Main UPI", "type": "UPI"})
	if accRec.Code != 201 {
		t.Fatalf("create account: %d %s", accRec.Code, accRec.Body.String())
	}
	var acc struct{ ID string `json:"id"` }
	_ = json.Unmarshal(accRec.Body.Bytes(), &acc)

	catRec := doJSON(t, h, "POST", "/v1/categories", tok, "", map[string]any{"name": "Stocks", "kind": "ASSET"})
	var cat struct{ ID string `json:"id"` }
	_ = json.Unmarshal(catRec.Body.Bytes(), &cat)

	// Buy 3 units * 12550 paise = 37650 paise
	txRec := doJSON(t, h, "POST", "/v1/transactions", tok, "", map[string]any{
		"tx_type":      "BUY_ASSET",
		"account_id":   acc.ID,
		"category_id":  cat.ID,
		"counterparty": "Broker",
		"occurred_at":  "2026-12-25",
		"items": []map[string]any{
			{"item_name": "NIFTYBEES", "quantity": 3, "unit_price_paise": 12550, "item_action": "BUY"},
		},
	})
	if txRec.Code != 201 {
		t.Fatalf("create tx: %d %s", txRec.Code, txRec.Body.String())
	}
	var txResp struct {
		Transaction struct {
			ID               string `json:"id"`
			TotalAmountPaise int64  `json:"total_amount_paise"`
		} `json:"transaction"`
	}
	_ = json.Unmarshal(txRec.Body.Bytes(), &txResp)
	if txResp.Transaction.TotalAmountPaise != 37650 {
		t.Fatalf("expected 37650 paise, got %d", txResp.Transaction.TotalAmountPaise)
	}

	// Daily summary reflects 37650 bought
	sumRec := doJSON(t, h, "GET", "/v1/summary/daily?date=2026-12-25", tok, "", nil)
	var sum struct {
		TotalBoughtPaise int64 `json:"total_bought_paise"`
	}
	_ = json.Unmarshal(sumRec.Body.Bytes(), &sum)
	if sum.TotalBoughtPaise != 37650 {
		t.Fatalf("expected summary bought=37650, got %d", sum.TotalBoughtPaise)
	}

	// Reverse the transaction (never hard-delete)
	revRec := doJSON(t, h, "POST", "/v1/transactions/"+txResp.Transaction.ID+"/reverse", tok, "", map[string]any{"reason": "typo"})
	if revRec.Code != 201 {
		t.Fatalf("reverse tx: %d %s", revRec.Code, revRec.Body.String())
	}

	// Daily summary after reversal excludes reversed tx
	sumAfter := doJSON(t, h, "GET", "/v1/summary/daily?date=2026-12-25", tok, "", nil)
	_ = json.Unmarshal(sumAfter.Body.Bytes(), &sum)
	if sum.TotalBoughtPaise != 0 {
		t.Fatalf("expected summary bought=0 after reversal, got %d", sum.TotalBoughtPaise)
	}

	// Reversing again returns 409
	revAgain := doJSON(t, h, "POST", "/v1/transactions/"+txResp.Transaction.ID+"/reverse", tok, "", map[string]any{"reason": "dup"})
	if revAgain.Code != 409 {
		t.Fatalf("expected 409 on double reversal, got %d", revAgain.Code)
	}
}

func TestIdempotencyAndConflictRejection(t *testing.T) {
	_, h, tok := newTestServer(t)

	accRec := doJSON(t, h, "POST", "/v1/accounts", tok, "", map[string]any{"name": "Cash", "type": "CASH"})
	var acc struct{ ID string `json:"id"` }
	_ = json.Unmarshal(accRec.Body.Bytes(), &acc)

	payload1 := map[string]any{
		"tx_type":            "EXPENSE",
		"account_id":         acc.ID,
		"total_amount_paise": 15000,
		"counterparty":       "Lunch",
	}
	r1 := doJSON(t, h, "POST", "/v1/transactions", tok, "idem-123", payload1)
	if r1.Code != 201 {
		t.Fatalf("first call: %d %s", r1.Code, r1.Body.String())
	}

	r2 := doJSON(t, h, "POST", "/v1/transactions", tok, "idem-123", payload1)
	if r2.Code != 201 || r2.Header().Get("X-Idempotent-Replay") != "true" {
		t.Fatalf("expected replay 201, got %d replay=%s", r2.Code, r2.Header().Get("X-Idempotent-Replay"))
	}

	// Conflicting payload with same key must be rejected with 409
	payload2 := map[string]any{
		"tx_type":            "EXPENSE",
		"account_id":         acc.ID,
		"total_amount_paise": 99900,
		"counterparty":       "Lunch",
	}
	r3 := doJSON(t, h, "POST", "/v1/transactions", tok, "idem-123", payload2)
	if r3.Code != 409 {
		t.Fatalf("expected 409 conflict, got %d %s", r3.Code, r3.Body.String())
	}
}

func TestHardSoftBudgetCapsAndCycleSweep(t *testing.T) {
	_, h, tok := newTestServer(t)

	accRec := doJSON(t, h, "POST", "/v1/accounts", tok, "", map[string]any{"name": "Bank", "type": "BANK"})
	var acc struct{ ID string `json:"id"` }
	_ = json.Unmarshal(accRec.Body.Bytes(), &acc)

	catSoftRec := doJSON(t, h, "POST", "/v1/categories", tok, "", map[string]any{"name": "Snacks", "kind": "EXPENSE"})
	var catSoft struct{ ID string `json:"id"` }
	_ = json.Unmarshal(catSoftRec.Body.Bytes(), &catSoft)

	catHardRec := doJSON(t, h, "POST", "/v1/categories", tok, "", map[string]any{"name": "Shopping", "kind": "EXPENSE"})
	var catHard struct{ ID string `json:"id"` }
	_ = json.Unmarshal(catHardRec.Body.Bytes(), &catHard)

	goalRec := doJSON(t, h, "POST", "/v1/goals", tok, "", map[string]any{
		"name":                 "Emergency Fund",
		"target_amount_paise":  500000,
		"current_amount_paise": 0,
	})
	var g struct{ ID string `json:"id"` }
	_ = json.Unmarshal(goalRec.Body.Bytes(), &g)

	// Soft cap 50000 paise (Rs 500) with SWEEP_TO_GOAL
	bSoft := doJSON(t, h, "POST", "/v1/budgets", tok, "", map[string]any{
		"category_id":     catSoft.ID,
		"cadence":         "MONTHLY",
		"cap_paise":       50000,
		"enforcement":     "SOFT",
		"rollover_policy": "SWEEP_TO_GOAL",
		"sweep_goal_id":   g.ID,
		"effective_from":  "2026-12-01",
	})
	if bSoft.Code != 201 {
		t.Fatalf("soft budget: %d %s", bSoft.Code, bSoft.Body.String())
	}

	// Hard cap 30000 paise (Rs 300)
	bHard := doJSON(t, h, "POST", "/v1/budgets", tok, "", map[string]any{
		"category_id":     catHard.ID,
		"cadence":         "MONTHLY",
		"cap_paise":       30000,
		"enforcement":     "HARD",
		"rollover_policy": "NONE",
		"effective_from":  "2026-12-01",
	})
	if bHard.Code != 201 {
		t.Fatalf("hard budget: %d %s", bHard.Code, bHard.Body.String())
	}

	// Spend 20000 in Snacks -> leaves 30000 unspent for sweep
	rOk := doJSON(t, h, "POST", "/v1/transactions", tok, "", map[string]any{
		"tx_type": "EXPENSE", "account_id": acc.ID, "category_id": catSoft.ID,
		"total_amount_paise": 20000, "occurred_at": "2026-12-10",
	})
	if rOk.Code != 201 {
		t.Fatalf("snacks tx: %d %s", rOk.Code, rOk.Body.String())
	}

	// Spend 40000 in Shopping -> blocked by HARD cap (422)
	rBlocked := doJSON(t, h, "POST", "/v1/transactions", tok, "", map[string]any{
		"tx_type": "EXPENSE", "account_id": acc.ID, "category_id": catHard.ID,
		"total_amount_paise": 40000, "occurred_at": "2026-12-10",
	})
	if rBlocked.Code != 422 {
		t.Fatalf("expected 422 hard cap block, got %d %s", rBlocked.Code, rBlocked.Body.String())
	}

	// Close cycle -> sweeps 30000 paise into Emergency Fund goal
	closeRec := doJSON(t, h, "POST", "/v1/budgets/close-cycle", tok, "", map[string]any{"period": "2026-12"})
	if closeRec.Code != 200 {
		t.Fatalf("close cycle: %d %s", closeRec.Code, closeRec.Body.String())
	}
	var closeRes struct {
		TotalSweptPaise int64 `json:"total_swept_paise"`
	}
	_ = json.Unmarshal(closeRec.Body.Bytes(), &closeRes)
	if closeRes.TotalSweptPaise != 30000 {
		t.Fatalf("expected sweep 30000, got %d", closeRes.TotalSweptPaise)
	}

	// Close again is idempotent (goal still has 30000, not 60000)
	_ = doJSON(t, h, "POST", "/v1/budgets/close-cycle", tok, "", map[string]any{"period": "2026-12"})
	gRec := doJSON(t, h, "GET", "/v1/goals", tok, "", nil)
	var gList struct {
		Goals []struct {
			CurrentAmountPaise int64 `json:"current_amount_paise"`
		} `json:"goals"`
	}
	_ = json.Unmarshal(gRec.Body.Bytes(), &gList)
	if len(gList.Goals) != 1 || gList.Goals[0].CurrentAmountPaise != 30000 {
		t.Fatalf("expected goal balance=30000, got %+v", gList.Goals)
	}
}

func TestDryRunDoesNotMutateSQLite(t *testing.T) {
	_, h, tok := newTestServer(t)

	accRec := doJSON(t, h, "POST", "/v1/accounts", tok, "", map[string]any{"name": "Wallet", "type": "CASH"})
	var acc struct{ ID string `json:"id"` }
	_ = json.Unmarshal(accRec.Body.Bytes(), &acc)

	dryRec := doJSON(t, h, "POST", "/v1/transactions", tok, "", map[string]any{
		"tx_type": "EXPENSE", "account_id": acc.ID, "total_amount_paise": 50000, "dry_run": true,
	})
	if dryRec.Code != 200 {
		t.Fatalf("dry run: %d %s", dryRec.Code, dryRec.Body.String())
	}

	listRec := doJSON(t, h, "GET", "/v1/transactions", tok, "", nil)
	var list struct {
		Transactions []any `json:"transactions"`
	}
	_ = json.Unmarshal(listRec.Body.Bytes(), &list)
	if len(list.Transactions) != 0 {
		t.Fatalf("expected 0 persisted transactions after dry_run, got %d", len(list.Transactions))
	}
}

func TestSavingsGoalSinkingFundAndCatchUp(t *testing.T) {
	now := time.Date(2026, 12, 25, 0, 0, 0, 0, time.UTC)
	target := "2027-07-23" // 210 days = 7 months
	res, err := goals.Simulate(goals.SimulateInput{
		TargetAmountPaise:  6000000, // ₹60,000
		CurrentAmountPaise: 1800000, // ₹18,000
		TargetDate:         &target,
		MissedPeriods:      1,
		Cadence:            "MONTHLY",
	}, now)
	if err != nil {
		t.Fatalf("simulate: %v", err)
	}
	if res.RemainingPaise != 4200000 {
		t.Fatalf("expected remaining 4200000, got %d", res.RemainingPaise)
	}
	if res.RequiredMonthlyPaise != 600000 { // ₹6,000/month
		t.Fatalf("expected required monthly 600000, got %d", res.RequiredMonthlyPaise)
	}
	if res.CatchUpDeltaPaise != 100000 { // 4200000/6 - 600000 = 100000 paise (₹1,000)
		t.Fatalf("expected catch-up delta 100000, got %d", res.CatchUpDeltaPaise)
	}
}
