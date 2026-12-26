package goals

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"math/big"
	"strings"
	"time"

	"github.com/google/uuid"
	"infimoney/money-backend/internal/audit"
	"infimoney/money-backend/internal/db"
)

var (
	ErrEmptyName     = errors.New("goal name is required")
	ErrInvalidTarget = errors.New("target_amount_paise must be positive")
	ErrInvalidAmount = errors.New("amount_paise must be positive")
	ErrNotFound      = errors.New("savings goal not found")
	ErrInvalidDate   = errors.New("target_date must be YYYY-MM-DD")
)

type Goal struct {
	ID                 string  `json:"id"`
	UserID             string  `json:"user_id"`
	Name               string  `json:"name"`
	TargetAmountPaise  int64   `json:"target_amount_paise"`
	CurrentAmountPaise int64   `json:"current_amount_paise"`
	RemainingPaise     int64   `json:"remaining_paise"`
	ProgressBps        int64   `json:"progress_bps"`
	TargetDate         *string `json:"target_date,omitempty"`
	ExpectedAPRBps     int64   `json:"expected_apr_bps"`
	LinkedAccountID    *string `json:"linked_account_id,omitempty"`
	CreatedAt          string  `json:"created_at"`
	UpdatedAt          string  `json:"updated_at"`
}

type CreateInput struct {
	Name               string  `json:"name"`
	TargetAmountPaise  int64   `json:"target_amount_paise"`
	CurrentAmountPaise int64   `json:"current_amount_paise"`
	TargetDate         *string `json:"target_date,omitempty"`
	ExpectedAPRBps     int64   `json:"expected_apr_bps"`
	LinkedAccountID    *string `json:"linked_account_id,omitempty"`
}

type AllocateInput struct {
	AmountPaise int64 `json:"amount_paise"`
	DryRun      bool  `json:"dry_run"`
}

type AllocateResult struct {
	DryRun                 bool  `json:"dry_run"`
	Goal                   Goal  `json:"goal"`
	PreviousAmountPaise    int64 `json:"previous_amount_paise"`
	AllocatedPaise         int64 `json:"allocated_paise"`
	NewAmountPaise         int64 `json:"new_amount_paise"`
	RemainingAfterPaise    int64 `json:"remaining_after_paise"`
	ProjectedCompletePaise bool  `json:"goal_reached"`
}

type SimulateInput struct {
	TargetAmountPaise     int64   `json:"target_amount_paise"`
	CurrentAmountPaise    int64   `json:"current_amount_paise"`
	TargetDate            *string `json:"target_date,omitempty"`
	PlannedMonthlyPaise   int64   `json:"planned_monthly_paise"`
	ExpectedAPRBps        int64   `json:"expected_apr_bps"`
	Cadence               string  `json:"cadence"` // WEEKLY or MONTHLY (default MONTHLY)
	OriginalMonthlyPaise  int64   `json:"original_monthly_paise"`
	MissedPeriods         int     `json:"missed_periods"`
}

type SimulateResult struct {
	TargetAmountPaise        int64   `json:"target_amount_paise"`
	CurrentAmountPaise       int64   `json:"current_amount_paise"`
	RemainingPaise           int64   `json:"remaining_paise"`
	ProgressBps              int64   `json:"progress_bps"`
	Cadence                  string  `json:"cadence"`
	PeriodsRemaining         int     `json:"periods_remaining"`
	RequiredPeriodicPaise    int64   `json:"required_periodic_paise"`
	RequiredMonthlyPaise     int64   `json:"required_monthly_paise"`
	CatchUpDeltaPaise        int64   `json:"catch_up_delta_paise"`
	ProjectedCompletionDate  *string `json:"projected_completion_date,omitempty"`
	ProjectedMonthsToTarget  int     `json:"projected_months_to_target"`
	ProjectedInterestPaise   int64   `json:"projected_interest_paise"`
	ExpectedAPRBps           int64   `json:"expected_apr_bps"`
	Assumptions              string  `json:"assumptions"`
}

type Service struct {
	db *db.DB
}

func NewService(d *db.DB) *Service {
	return &Service{db: d}
}

func populateComputed(g *Goal) {
	rem := g.TargetAmountPaise - g.CurrentAmountPaise
	if rem < 0 {
		rem = 0
	}
	g.RemainingPaise = rem
	if g.TargetAmountPaise > 0 {
		g.ProgressBps = (g.CurrentAmountPaise * 10000) / g.TargetAmountPaise
		if g.ProgressBps > 10000 {
			g.ProgressBps = 10000
		}
	}
}

func (s *Service) Create(ctx context.Context, userID string, in CreateInput) (Goal, error) {
	name := strings.TrimSpace(in.Name)
	if name == "" {
		return Goal{}, ErrEmptyName
	}
	if in.TargetAmountPaise <= 0 {
		return Goal{}, ErrInvalidTarget
	}
	if in.CurrentAmountPaise < 0 {
		return Goal{}, ErrInvalidAmount
	}
	if in.ExpectedAPRBps < 0 {
		in.ExpectedAPRBps = 0
	}
	var targetDate *string
	if in.TargetDate != nil && strings.TrimSpace(*in.TargetDate) != "" {
		td := strings.TrimSpace(*in.TargetDate)
		if _, err := time.Parse("2006-01-02", td); err != nil {
			return Goal{}, ErrInvalidDate
		}
		targetDate = &td
	}
	var linkedAcc *string
	if in.LinkedAccountID != nil && strings.TrimSpace(*in.LinkedAccountID) != "" {
		la := strings.TrimSpace(*in.LinkedAccountID)
		linkedAcc = &la
	}

	now := db.NowUTC()
	g := Goal{
		ID:                 "goal_" + uuid.NewString()[:12],
		UserID:             userID,
		Name:               name,
		TargetAmountPaise:  in.TargetAmountPaise,
		CurrentAmountPaise: in.CurrentAmountPaise,
		TargetDate:         targetDate,
		ExpectedAPRBps:     in.ExpectedAPRBps,
		LinkedAccountID:    linkedAcc,
		CreatedAt:          now,
		UpdatedAt:          now,
	}
	populateComputed(&g)

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		_, err := tx.ExecContext(ctx, `
			INSERT INTO savings_goals (id, user_id, name, target_amount_paise, current_amount_paise, target_date, expected_apr_bps, linked_account_id, created_at, updated_at)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		`, g.ID, g.UserID, g.Name, g.TargetAmountPaise, g.CurrentAmountPaise, g.TargetDate, g.ExpectedAPRBps, g.LinkedAccountID, g.CreatedAt, g.UpdatedAt)
		return err
	})
	if err != nil {
		return Goal{}, fmt.Errorf("create goal: %w", err)
	}
	return g, nil
}

func (s *Service) List(ctx context.Context, userID string) ([]Goal, error) {
	rows, err := s.db.SQL.QueryContext(ctx, `
		SELECT id, user_id, name, target_amount_paise, current_amount_paise, target_date, expected_apr_bps, linked_account_id, created_at, updated_at
		FROM savings_goals
		WHERE user_id = ?
		ORDER BY created_at ASC
	`, userID)
	if err != nil {
		return nil, fmt.Errorf("list goals: %w", err)
	}
	defer rows.Close()

	out := make([]Goal, 0)
	for rows.Next() {
		var g Goal
		var td, la sql.NullString
		if err := rows.Scan(&g.ID, &g.UserID, &g.Name, &g.TargetAmountPaise, &g.CurrentAmountPaise, &td, &g.ExpectedAPRBps, &la, &g.CreatedAt, &g.UpdatedAt); err != nil {
			return nil, err
		}
		if td.Valid {
			v := td.String
			g.TargetDate = &v
		}
		if la.Valid {
			v := la.String
			g.LinkedAccountID = &v
		}
		populateComputed(&g)
		out = append(out, g)
	}
	return out, rows.Err()
}

func (s *Service) Get(ctx context.Context, userID, id string) (Goal, error) {
	list, err := s.List(ctx, userID)
	if err != nil {
		return Goal{}, err
	}
	for _, g := range list {
		if g.ID == id {
			return g, nil
		}
	}
	return Goal{}, ErrNotFound
}

func (s *Service) Allocate(ctx context.Context, userID, actorType, traceID, goalID string, in AllocateInput) (AllocateResult, error) {
	if in.AmountPaise <= 0 {
		return AllocateResult{}, ErrInvalidAmount
	}

	var res AllocateResult
	if in.DryRun {
		g, err := s.Get(ctx, userID, goalID)
		if err != nil {
			return AllocateResult{}, err
		}
		res = AllocateResult{
			DryRun:              true,
			PreviousAmountPaise: g.CurrentAmountPaise,
			AllocatedPaise:      in.AmountPaise,
			NewAmountPaise:      g.CurrentAmountPaise + in.AmountPaise,
		}
		g.CurrentAmountPaise = res.NewAmountPaise
		populateComputed(&g)
		res.Goal = g
		res.RemainingAfterPaise = g.RemainingPaise
		res.ProjectedCompletePaise = g.CurrentAmountPaise >= g.TargetAmountPaise
		return res, nil
	}

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		g, err := scanGoalTx(ctx, tx, userID, goalID)
		if err != nil {
			return err
		}
		prev := g.CurrentAmountPaise
		newAmt := prev + in.AmountPaise
		now := db.NowUTC()
		if _, err := tx.ExecContext(ctx, `
			UPDATE savings_goals SET current_amount_paise = ?, updated_at = ?
			WHERE id = ? AND user_id = ?
		`, newAmt, now, goalID, userID); err != nil {
			return err
		}
		g.CurrentAmountPaise = newAmt
		g.UpdatedAt = now
		populateComputed(&g)

		res = AllocateResult{
			DryRun:                 false,
			Goal:                   g,
			PreviousAmountPaise:    prev,
			AllocatedPaise:         in.AmountPaise,
			NewAmountPaise:         newAmt,
			RemainingAfterPaise:    g.RemainingPaise,
			ProjectedCompletePaise: g.CurrentAmountPaise >= g.TargetAmountPaise,
		}
		return audit.RecordTx(ctx, tx, userID, actorType, "goal.allocate", traceID, map[string]any{
			"goal_id":         goalID,
			"allocated_paise": in.AmountPaise,
			"new_total_paise": newAmt,
		})
	})
	return res, err
}

// AllocateTx increments a goal's balance inside an existing transaction (used by budget sweep).
func AllocateTx(ctx context.Context, tx *sql.Tx, userID, goalID string, amountPaise int64) error {
	if amountPaise <= 0 {
		return nil
	}
	res, err := tx.ExecContext(ctx, `
		UPDATE savings_goals
		SET current_amount_paise = current_amount_paise + ?, updated_at = ?
		WHERE id = ? AND user_id = ?
	`, amountPaise, db.NowUTC(), goalID, userID)
	if err != nil {
		return err
	}
	n, _ := res.RowsAffected()
	if n == 0 {
		return ErrNotFound
	}
	return nil
}

func scanGoalTx(ctx context.Context, tx *sql.Tx, userID, goalID string) (Goal, error) {
	var g Goal
	var td, la sql.NullString
	err := tx.QueryRowContext(ctx, `
		SELECT id, user_id, name, target_amount_paise, current_amount_paise, target_date, expected_apr_bps, linked_account_id, created_at, updated_at
		FROM savings_goals
		WHERE id = ? AND user_id = ?
	`, goalID, userID).Scan(&g.ID, &g.UserID, &g.Name, &g.TargetAmountPaise, &g.CurrentAmountPaise, &td, &g.ExpectedAPRBps, &la, &g.CreatedAt, &g.UpdatedAt)
	if errors.Is(err, sql.ErrNoRows) {
		return Goal{}, ErrNotFound
	}
	if err != nil {
		return Goal{}, err
	}
	if td.Valid {
		v := td.String
		g.TargetDate = &v
	}
	if la.Valid {
		v := la.String
		g.LinkedAccountID = &v
	}
	populateComputed(&g)
	return g, nil
}

// Simulate computes deterministic sinking-fund deposits, catch-up deltas, and
// projected completion dates using exact big.Rat arithmetic (zero floating-point currency math).
func Simulate(in SimulateInput, now time.Time) (SimulateResult, error) {
	if in.TargetAmountPaise <= 0 {
		return SimulateResult{}, ErrInvalidTarget
	}
	if in.CurrentAmountPaise < 0 {
		return SimulateResult{}, ErrInvalidAmount
	}
	cadence := strings.ToUpper(strings.TrimSpace(in.Cadence))
	if cadence != "WEEKLY" {
		cadence = "MONTHLY"
	}
	remaining := in.TargetAmountPaise - in.CurrentAmountPaise
	if remaining < 0 {
		remaining = 0
	}
	progressBps := (in.CurrentAmountPaise * 10000) / in.TargetAmountPaise
	if progressBps > 10000 {
		progressBps = 10000
	}

	periodsPerYear := int64(12)
	if cadence == "WEEKLY" {
		periodsPerYear = 52
	}

	res := SimulateResult{
		TargetAmountPaise:  in.TargetAmountPaise,
		CurrentAmountPaise: in.CurrentAmountPaise,
		RemainingPaise:     remaining,
		ProgressBps:        progressBps,
		Cadence:            cadence,
		ExpectedAPRBps:     in.ExpectedAPRBps,
	}

	if remaining == 0 {
		today := now.Format("2006-01-02")
		res.ProjectedCompletionDate = &today
		res.Assumptions = "Goal already reached."
		return res, nil
	}

	// Calculate periods remaining from target_date if provided.
	var periodsRemaining int
	if in.TargetDate != nil && strings.TrimSpace(*in.TargetDate) != "" {
		td, err := time.Parse("2006-01-02", strings.TrimSpace(*in.TargetDate))
		if err != nil {
			return SimulateResult{}, ErrInvalidDate
		}
		today := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.UTC)
		days := int(td.Sub(today).Hours() / 24)
		if days < 1 {
			days = 1
		}
		if cadence == "WEEKLY" {
			periodsRemaining = ceilDivInt(days, 7)
		} else {
			// Approximate calendar months ceiling using 30-day blocks.
			periodsRemaining = ceilDivInt(days, 30)
		}
		if periodsRemaining < 1 {
			periodsRemaining = 1
		}
		res.PeriodsRemaining = periodsRemaining
		res.RequiredPeriodicPaise = requiredPeriodicDepositPaise(in.TargetAmountPaise, in.CurrentAmountPaise, in.ExpectedAPRBps, periodsPerYear, periodsRemaining)
		if cadence == "WEEKLY" {
			// Convert weekly deposit to monthly equivalent (52/12).
			res.RequiredMonthlyPaise = ceilDiv(res.RequiredPeriodicPaise*52, 12)
		} else {
			res.RequiredMonthlyPaise = res.RequiredPeriodicPaise
		}
		// Catch-up delta: difference vs original planned periodic contribution or missed periods.
		if in.OriginalMonthlyPaise > 0 {
			baseline := in.OriginalMonthlyPaise
			if cadence == "WEEKLY" {
				baseline = ceilDiv(in.OriginalMonthlyPaise*12, 52)
			}
			if res.RequiredPeriodicPaise > baseline {
				res.CatchUpDeltaPaise = res.RequiredPeriodicPaise - baseline
			}
		} else if in.MissedPeriods > 0 {
			effective := periodsRemaining - in.MissedPeriods
			if effective < 1 {
				effective = 1
			}
			catchUpReq := requiredPeriodicDepositPaise(in.TargetAmountPaise, in.CurrentAmountPaise, in.ExpectedAPRBps, periodsPerYear, effective)
			if catchUpReq > res.RequiredPeriodicPaise {
				res.CatchUpDeltaPaise = catchUpReq - res.RequiredPeriodicPaise
			}
		}
		tdStr := td.Format("2006-01-02")
		res.ProjectedCompletionDate = &tdStr
		res.ProjectedMonthsToTarget = ceilDivInt(days, 30)
	}

	// If planned_monthly_paise is provided, project completion date & months forward using exact big.Rat compounding.
	if in.PlannedMonthlyPaise > 0 {
		depositPerPeriod := in.PlannedMonthlyPaise
		if cadence == "WEEKLY" {
			depositPerPeriod = ceilDiv(in.PlannedMonthlyPaise*12, 52)
		}
		months, interest := projectPeriodsToGoal(in.TargetAmountPaise, in.CurrentAmountPaise, depositPerPeriod, in.ExpectedAPRBps, periodsPerYear)
		res.ProjectedInterestPaise = interest
		if cadence == "WEEKLY" {
			projDate := now.AddDate(0, 0, months*7).Format("2006-01-02")
			res.ProjectedCompletionDate = &projDate
			res.ProjectedMonthsToTarget = ceilDivInt(months*7, 30)
		} else {
			projDate := now.AddDate(0, months, 0).Format("2006-01-02")
			res.ProjectedCompletionDate = &projDate
			res.ProjectedMonthsToTarget = months
		}
		if res.RequiredMonthlyPaise == 0 {
			res.RequiredMonthlyPaise = in.PlannedMonthlyPaise
			res.RequiredPeriodicPaise = depositPerPeriod
		}
	}

	if in.ExpectedAPRBps == 0 {
		res.Assumptions = "0% APR assumed; exact integer paise math; 30-day months (52 weeks/year)."
	} else {
		res.Assumptions = fmt.Sprintf("Compounded per %s period at %d bps APR using exact rational arithmetic.", strings.ToLower(cadence), in.ExpectedAPRBps)
	}
	return res, nil
}

// requiredPeriodicDepositPaise solves for PMT using exact rational math (big.Rat):
// FV = PV*(1+r)^n + PMT * ((1+r)^n - 1) / r
// => PMT = ceil((Target - PV*(1+r)^n) * r / ((1+r)^n - 1))
func requiredPeriodicDepositPaise(target, current, aprBps, periodsPerYear int64, n int) int64 {
	if n <= 0 {
		rem := target - current
		if rem < 0 {
			return 0
		}
		return rem
	}
	if aprBps <= 0 {
		rem := target - current
		if rem <= 0 {
			return 0
		}
		return ceilDiv(rem, int64(n))
	}

	r := big.NewRat(aprBps, 10000*periodsPerYear)
	onePlusR := new(big.Rat).Add(big.NewRat(1, 1), r)
	pow := ratPow(onePlusR, n)
	pvGrown := new(big.Rat).Mul(big.NewRat(current, 1), pow)
	shortfall := new(big.Rat).Sub(big.NewRat(target, 1), pvGrown)
	if shortfall.Sign() <= 0 {
		return 0
	}
	denom := new(big.Rat).Sub(pow, big.NewRat(1, 1))
	pmt := new(big.Rat).Quo(new(big.Rat).Mul(shortfall, r), denom)
	return ratCeilInt64(pmt)
}

func projectPeriodsToGoal(target, current, deposit, aprBps, periodsPerYear int64) (int, int64) {
	if deposit <= 0 && aprBps <= 0 {
		return 0, 0
	}
	bal := big.NewRat(current, 1)
	tgt := big.NewRat(target, 1)
	dep := big.NewRat(deposit, 1)
	r := big.NewRat(aprBps, 10000*periodsPerYear)
	totalInterest := big.NewRat(0, 1)

	const maxPeriods = 1200 // 100 years monthly safety cap
	for p := 1; p <= maxPeriods; p++ {
		if aprBps > 0 {
			interest := new(big.Rat).Mul(bal, r)
			bal.Add(bal, interest)
			totalInterest.Add(totalInterest, interest)
		}
		bal.Add(bal, dep)
		if bal.Cmp(tgt) >= 0 {
			return p, ratFloorInt64(totalInterest)
		}
	}
	return maxPeriods, ratFloorInt64(totalInterest)
}

func ratPow(base *big.Rat, n int) *big.Rat {
	res := big.NewRat(1, 1)
	for i := 0; i < n; i++ {
		res.Mul(res, base)
	}
	return res
}

func ratCeilInt64(r *big.Rat) int64 {
	num := new(big.Int).Set(r.Num())
	den := r.Denom()
	q, rem := new(big.Int).QuoRem(num, den, new(big.Int))
	if rem.Sign() > 0 {
		q.Add(q, big.NewInt(1))
	}
	if q.Sign() < 0 {
		return 0
	}
	return q.Int64()
}

func ratFloorInt64(r *big.Rat) int64 {
	num := new(big.Int).Set(r.Num())
	den := r.Denom()
	q := new(big.Int).Quo(num, den)
	return q.Int64()
}

func ceilDiv(a, b int64) int64 {
	if b <= 0 || a <= 0 {
		return 0
	}
	return (a + b - 1) / b
}

func ceilDivInt(a, b int) int {
	if b <= 0 || a <= 0 {
		return 0
	}
	return (a + b - 1) / b
}
