package budgets

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/google/uuid"
	"infimoney/money-backend/internal/audit"
	"infimoney/money-backend/internal/db"
	"infimoney/money-backend/internal/goals"
)

var (
	ErrInvalidCadence     = errors.New("cadence must be WEEKLY, MONTHLY, or CUSTOM_DAYS")
	ErrInvalidEnforcement = errors.New("enforcement must be SOFT or HARD")
	ErrInvalidRollover    = errors.New("rollover_policy must be NONE, CARRY_UNUSED, or SWEEP_TO_GOAL")
	ErrInvalidCap         = errors.New("cap_paise must be positive")
	ErrInvalidPeriod      = errors.New("period must be YYYY-MM")
	ErrMissingSweepGoal   = errors.New("sweep_goal_id is required when rollover_policy is SWEEP_TO_GOAL")
	ErrHardCapExceeded    = errors.New("hard budget cap exceeded")
)

type Schedule struct {
	ID             string  `json:"id"`
	UserID         string  `json:"user_id"`
	CategoryID     *string `json:"category_id,omitempty"`
	CategoryName   string  `json:"category_name,omitempty"`
	Cadence        string  `json:"cadence"`
	CadenceDays    *int    `json:"cadence_days,omitempty"`
	CapPaise       int64   `json:"cap_paise"`
	CarryoverPaise int64   `json:"carryover_paise"`
	Enforcement    string  `json:"enforcement"`
	RolloverPolicy string  `json:"rollover_policy"`
	SweepGoalID    *string `json:"sweep_goal_id,omitempty"`
	EffectiveFrom  string  `json:"effective_from"`
	EffectiveUntil *string `json:"effective_until,omitempty"`
	CreatedAt      string  `json:"created_at"`
}

type CreateInput struct {
	CategoryID     *string `json:"category_id,omitempty"`
	Cadence        string  `json:"cadence"`
	CadenceDays    *int    `json:"cadence_days,omitempty"`
	CapPaise       int64   `json:"cap_paise"`
	Enforcement    string  `json:"enforcement"`
	RolloverPolicy string  `json:"rollover_policy"`
	SweepGoalID    *string `json:"sweep_goal_id,omitempty"`
	EffectiveFrom  string  `json:"effective_from"`
	EffectiveUntil *string `json:"effective_until,omitempty"`
}

type StatusItem struct {
	BudgetID                 string  `json:"budget_id"`
	CategoryID               *string `json:"category_id,omitempty"`
	CategoryName             string  `json:"category_name"`
	Cadence                  string  `json:"cadence"`
	Enforcement              string  `json:"enforcement"`
	RolloverPolicy           string  `json:"rollover_policy"`
	SweepGoalID              *string `json:"sweep_goal_id,omitempty"`
	Period                   string  `json:"period"`
	AllocatedCapPaise        int64   `json:"allocated_cap_paise"`
	BaseCapPaise             int64   `json:"base_cap_paise"`
	CarryoverInPaise         int64   `json:"carryover_in_paise"`
	SpentPaise               int64   `json:"spent_paise"`
	RemainingPaise           int64   `json:"remaining_paise"`
	UtilizationBps           int64   `json:"utilization_bps"`
	DaysElapsed              int     `json:"days_elapsed"`
	DaysRemaining            int     `json:"days_remaining"`
	BurnRatePerDayPaise      int64   `json:"burn_rate_per_day_paise"`
	RemainingDailyAllowPaise int64   `json:"remaining_daily_allowance_paise"`
	ProjectedSpendPaise      int64   `json:"projected_spend_paise"`
	DriftAlert               bool    `json:"drift_alert"`
	Overspent                bool    `json:"overspent"`
	CycleClosed              bool    `json:"cycle_closed"`
}

type StatusReport struct {
	Period           string       `json:"period"`
	TotalCapPaise    int64        `json:"total_cap_paise"`
	TotalSpentPaise  int64        `json:"total_spent_paise"`
	TotalRemainPaise int64        `json:"total_remaining_paise"`
	Items            []StatusItem `json:"items"`
}

type CapEvaluation struct {
	BudgetID       string `json:"budget_id"`
	CategoryID     string `json:"category_id"`
	Enforcement    string `json:"enforcement"`
	CapPaise       int64  `json:"cap_paise"`
	SpentBefore    int64  `json:"spent_before_paise"`
	ProjectedSpent int64  `json:"projected_spent_paise"`
	Exceeded       bool   `json:"exceeded"`
	Blocked        bool   `json:"blocked"`
	Message        string `json:"message"`
}

type CloseCycleInput struct {
	Period   string `json:"period"` // YYYY-MM
	BudgetID string `json:"budget_id,omitempty"`
	DryRun   bool   `json:"dry_run"`
}

type CloseCycleItem struct {
	BudgetID        string  `json:"budget_id"`
	CategoryName    string  `json:"category_name"`
	Period          string  `json:"period"`
	CapPaise        int64   `json:"cap_paise"`
	CarryoverIn     int64   `json:"carryover_in_paise"`
	SpentPaise      int64   `json:"spent_paise"`
	UnspentPaise    int64   `json:"unspent_paise"`
	RolloverPolicy  string  `json:"rollover_policy"`
	CarriedOutPaise int64   `json:"carried_out_paise"`
	SweptPaise      int64   `json:"swept_paise"`
	SweepGoalID     *string `json:"sweep_goal_id,omitempty"`
	AlreadyClosed   bool    `json:"already_closed"`
}

type CloseCycleResult struct {
	DryRun          bool             `json:"dry_run"`
	Period          string           `json:"period"`
	TotalSweptPaise int64            `json:"total_swept_paise"`
	Items           []CloseCycleItem `json:"items"`
}

type Service struct {
	db *db.DB
}

func NewService(d *db.DB) *Service {
	return &Service{db: d}
}

func (s *Service) Create(ctx context.Context, userID string, in CreateInput) (Schedule, error) {
	cadence := strings.ToUpper(strings.TrimSpace(in.Cadence))
	if cadence != "WEEKLY" && cadence != "MONTHLY" && cadence != "CUSTOM_DAYS" {
		return Schedule{}, ErrInvalidCadence
	}
	if cadence == "CUSTOM_DAYS" && (in.CadenceDays == nil || *in.CadenceDays <= 0) {
		return Schedule{}, errors.New("cadence_days must be positive for CUSTOM_DAYS")
	}
	if in.CapPaise <= 0 {
		return Schedule{}, ErrInvalidCap
	}
	enforcement := strings.ToUpper(strings.TrimSpace(in.Enforcement))
	if enforcement == "" {
		enforcement = "SOFT"
	}
	if enforcement != "SOFT" && enforcement != "HARD" {
		return Schedule{}, ErrInvalidEnforcement
	}
	rollover := strings.ToUpper(strings.TrimSpace(in.RolloverPolicy))
	if rollover == "" {
		rollover = "NONE"
	}
	if rollover != "NONE" && rollover != "CARRY_UNUSED" && rollover != "SWEEP_TO_GOAL" {
		return Schedule{}, ErrInvalidRollover
	}
	var sweepGoalID *string
	if in.SweepGoalID != nil && strings.TrimSpace(*in.SweepGoalID) != "" {
		v := strings.TrimSpace(*in.SweepGoalID)
		sweepGoalID = &v
	}
	if rollover == "SWEEP_TO_GOAL" && sweepGoalID == nil {
		return Schedule{}, ErrMissingSweepGoal
	}
	var catID *string
	if in.CategoryID != nil && strings.TrimSpace(*in.CategoryID) != "" {
		v := strings.TrimSpace(*in.CategoryID)
		catID = &v
	}
	effectiveFrom := strings.TrimSpace(in.EffectiveFrom)
	if effectiveFrom == "" {
		effectiveFrom = time.Now().UTC().Format("2006-01") + "-01"
	}
	var effectiveUntil *string
	if in.EffectiveUntil != nil && strings.TrimSpace(*in.EffectiveUntil) != "" {
		v := strings.TrimSpace(*in.EffectiveUntil)
		effectiveUntil = &v
	}

	sch := Schedule{
		ID:             "bud_" + uuid.NewString()[:12],
		UserID:         userID,
		CategoryID:     catID,
		Cadence:        cadence,
		CadenceDays:    in.CadenceDays,
		CapPaise:       in.CapPaise,
		Enforcement:    enforcement,
		RolloverPolicy: rollover,
		SweepGoalID:    sweepGoalID,
		EffectiveFrom:  effectiveFrom,
		EffectiveUntil: effectiveUntil,
		CreatedAt:      db.NowUTC(),
	}

	err := s.db.WithTx(ctx, func(tx *sql.Tx) error {
		_, err := tx.ExecContext(ctx, `
			INSERT INTO budget_schedules (id, user_id, category_id, cadence, cadence_days, cap_paise, enforcement, rollover_policy, sweep_goal_id, effective_from, effective_until, carryover_paise, created_at)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
		`, sch.ID, sch.UserID, sch.CategoryID, sch.Cadence, sch.CadenceDays, sch.CapPaise, sch.Enforcement, sch.RolloverPolicy, sch.SweepGoalID, sch.EffectiveFrom, sch.EffectiveUntil, sch.CreatedAt)
		return err
	})
	if err != nil {
		return Schedule{}, fmt.Errorf("create budget: %w", err)
	}
	return sch, nil
}

func (s *Service) List(ctx context.Context, userID string) ([]Schedule, error) {
	return listSchedulesQ(ctx, s.db.SQL, userID)
}

func listSchedulesQ(ctx context.Context, q interface {
	QueryContext(context.Context, string, ...any) (*sql.Rows, error)
}, userID string) ([]Schedule, error) {
	rows, err := q.QueryContext(ctx, `
		SELECT b.id, b.user_id, b.category_id, COALESCE(c.name, 'Overall Monthly'), b.cadence, b.cadence_days,
		       b.cap_paise, b.carryover_paise, b.enforcement, b.rollover_policy, b.sweep_goal_id,
		       b.effective_from, b.effective_until, b.created_at
		FROM budget_schedules b
		LEFT JOIN categories c ON c.id = b.category_id
		WHERE b.user_id = ?
		ORDER BY b.created_at ASC
	`, userID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]Schedule, 0)
	for rows.Next() {
		var sc Schedule
		var catID, sweepID, effUntil sql.NullString
		var cd sql.NullInt64
		if err := rows.Scan(&sc.ID, &sc.UserID, &catID, &sc.CategoryName, &sc.Cadence, &cd,
			&sc.CapPaise, &sc.CarryoverPaise, &sc.Enforcement, &sc.RolloverPolicy, &sweepID,
			&sc.EffectiveFrom, &effUntil, &sc.CreatedAt); err != nil {
			return nil, err
		}
		if catID.Valid {
			v := catID.String
			sc.CategoryID = &v
		}
		if cd.Valid {
			v := int(cd.Int64)
			sc.CadenceDays = &v
		}
		if sweepID.Valid {
			v := sweepID.String
			sc.SweepGoalID = &v
		}
		if effUntil.Valid {
			v := effUntil.String
			sc.EffectiveUntil = &v
		}
		out = append(out, sc)
	}
	return out, rows.Err()
}

func periodBounds(period string) (start, end time.Time, err error) {
	if strings.TrimSpace(period) == "" {
		period = time.Now().UTC().Format("2006-01")
	}
	t, err := time.Parse("2006-01", period)
	if err != nil {
		return time.Time{}, time.Time{}, ErrInvalidPeriod
	}
	start = time.Date(t.Year(), t.Month(), 1, 0, 0, 0, 0, time.UTC)
	end = start.AddDate(0, 1, 0)
	return start, end, nil
}

func spentForBudgetQ(ctx context.Context, q interface {
	QueryRowContext(context.Context, string, ...any) *sql.Row
}, userID string, categoryID *string, startISO, endISO string) (int64, error) {
	var spent int64
	if categoryID != nil && *categoryID != "" {
		err := q.QueryRowContext(ctx, `
			SELECT COALESCE(SUM(t.total_amount_paise), 0)
			FROM transactions t
			WHERE t.user_id = ?
			  AND t.tx_type = 'EXPENSE'
			  AND t.category_id = ?
			  AND t.occurred_at >= ? AND t.occurred_at < ?
			  AND NOT EXISTS (
			      SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL'
			  )
		`, userID, *categoryID, startISO, endISO).Scan(&spent)
		return spent, err
	}
	err := q.QueryRowContext(ctx, `
		SELECT COALESCE(SUM(t.total_amount_paise), 0)
		FROM transactions t
		WHERE t.user_id = ?
		  AND t.tx_type = 'EXPENSE'
		  AND t.occurred_at >= ? AND t.occurred_at < ?
		  AND NOT EXISTS (
		      SELECT 1 FROM transactions r WHERE r.reverses_tx_id = t.id AND r.tx_type = 'REVERSAL'
		  )
	`, userID, startISO, endISO).Scan(&spent)
	return spent, err
}

// EvaluateCapsTx checks active budgets matching categoryID (plus overall budgets)
// for a proposed expense occurring at occurredAt.
func EvaluateCapsTx(ctx context.Context, tx *sql.Tx, userID string, categoryID *string, amountPaise int64, occurredAt time.Time) ([]CapEvaluation, error) {
	schedules, err := listSchedulesQ(ctx, tx, userID)
	if err != nil {
		return nil, err
	}
	period := occurredAt.UTC().Format("2006-01")
	start, end, err := periodBounds(period)
	if err != nil {
		return nil, err
	}
	startISO := start.Format("2006-01-02T00:00:00Z")
	endISO := end.Format("2006-01-02T00:00:00Z")

	evals := make([]CapEvaluation, 0)
	for _, sc := range schedules {
		if sc.EffectiveFrom > end.Format("2006-01-02") {
			continue
		}
		if sc.EffectiveUntil != nil && *sc.EffectiveUntil < start.Format("2006-01-02") {
			continue
		}
		matches := false
		if sc.CategoryID == nil {
			matches = true
		} else if categoryID != nil && *sc.CategoryID == *categoryID {
			matches = true
		}
		if !matches {
			continue
		}

		spentBefore, err := spentForBudgetQ(ctx, tx, userID, sc.CategoryID, startISO, endISO)
		if err != nil {
			return nil, err
		}
		effectiveCap := sc.CapPaise + sc.CarryoverPaise
		projected := spentBefore + amountPaise
		exceeded := projected > effectiveCap
		blocked := exceeded && sc.Enforcement == "HARD"
		catStr := ""
		if sc.CategoryID != nil {
			catStr = *sc.CategoryID
		}
		msg := fmt.Sprintf("within %s cap (%d/%d paise)", sc.CategoryName, projected, effectiveCap)
		if blocked {
			msg = fmt.Sprintf("blocked by HARD budget cap on %s (%d > %d paise)", sc.CategoryName, projected, effectiveCap)
		} else if exceeded {
			msg = fmt.Sprintf("warning: exceeds SOFT budget cap on %s (%d > %d paise)", sc.CategoryName, projected, effectiveCap)
		}
		evals = append(evals, CapEvaluation{
			BudgetID:       sc.ID,
			CategoryID:     catStr,
			Enforcement:    sc.Enforcement,
			CapPaise:       effectiveCap,
			SpentBefore:    spentBefore,
			ProjectedSpent: projected,
			Exceeded:       exceeded,
			Blocked:        blocked,
			Message:        msg,
		})
	}
	return evals, nil
}

func (s *Service) Status(ctx context.Context, userID, period string, now time.Time) (StatusReport, error) {
	if strings.TrimSpace(period) == "" {
		period = now.UTC().Format("2006-01")
	}
	start, end, err := periodBounds(period)
	if err != nil {
		return StatusReport{}, err
	}
	schedules, err := s.List(ctx, userID)
	if err != nil {
		return StatusReport{}, err
	}
	startISO := start.Format("2006-01-02T00:00:00Z")
	endISO := end.Format("2006-01-02T00:00:00Z")
	daysInMonth := int(end.Sub(start).Hours() / 24)
	if daysInMonth < 1 {
		daysInMonth = 30
	}
	daysElapsed := daysInMonth
	daysRemaining := 0
	today := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.UTC)
	if !today.Before(start) && today.Before(end) {
		daysElapsed = int(today.Sub(start).Hours()/24) + 1
		daysRemaining = daysInMonth - daysElapsed + 1
	} else if today.Before(start) {
		daysElapsed = 0
		daysRemaining = daysInMonth
	}

	report := StatusReport{Period: period, Items: make([]StatusItem, 0, len(schedules))}
	// Track total using overall budget if present, otherwise sum of category budgets.
	hasOverall := false
	var overallCap, overallSpent int64

	for _, sc := range schedules {
		if sc.EffectiveFrom > end.Format("2006-01-02") {
			continue
		}
		if sc.EffectiveUntil != nil && *sc.EffectiveUntil < start.Format("2006-01-02") {
			continue
		}
		spent, err := spentForBudgetQ(ctx, s.db.SQL, userID, sc.CategoryID, startISO, endISO)
		if err != nil {
			return StatusReport{}, err
		}
		effectiveCap := sc.CapPaise + sc.CarryoverPaise
		rem := effectiveCap - spent
		utilBps := int64(0)
		if effectiveCap > 0 {
			utilBps = (spent * 10000) / effectiveCap
		}
		burnRate := int64(0)
		projected := spent
		if daysElapsed > 0 {
			burnRate = spent / int64(daysElapsed)
			projected = (spent * int64(daysInMonth)) / int64(daysElapsed)
		}
		remDaily := int64(0)
		if daysRemaining > 0 && rem > 0 {
			remDaily = rem / int64(daysRemaining)
		}
		var closed int
		_ = s.db.SQL.QueryRowContext(ctx, `SELECT COUNT(*) FROM budget_cycle_closures WHERE budget_id = ? AND period_key = ?`, sc.ID, period).Scan(&closed)

		item := StatusItem{
			BudgetID:                 sc.ID,
			CategoryID:               sc.CategoryID,
			CategoryName:             sc.CategoryName,
			Cadence:                  sc.Cadence,
			Enforcement:              sc.Enforcement,
			RolloverPolicy:           sc.RolloverPolicy,
			SweepGoalID:              sc.SweepGoalID,
			Period:                   period,
			AllocatedCapPaise:        effectiveCap,
			BaseCapPaise:             sc.CapPaise,
			CarryoverInPaise:         sc.CarryoverPaise,
			SpentPaise:               spent,
			RemainingPaise:           rem,
			UtilizationBps:           utilBps,
			DaysElapsed:              daysElapsed,
			DaysRemaining:            daysRemaining,
			BurnRatePerDayPaise:      burnRate,
			RemainingDailyAllowPaise: remDaily,
			ProjectedSpendPaise:      projected,
			DriftAlert:               projected > effectiveCap || spent > effectiveCap,
			Overspent:                spent > effectiveCap,
			CycleClosed:              closed > 0,
		}
		report.Items = append(report.Items, item)
		if sc.CategoryID == nil {
			hasOverall = true
			overallCap += effectiveCap
			overallSpent += spent
		} else if !hasOverall {
			report.TotalCapPaise += effectiveCap
			report.TotalSpentPaise += spent
		}
	}
	if hasOverall {
		report.TotalCapPaise = overallCap
		report.TotalSpentPaise = overallSpent
	}
	report.TotalRemainPaise = report.TotalCapPaise - report.TotalSpentPaise
	return report, nil
}

// CloseCycle idempotently closes budget schedules for period (YYYY-MM), applying
// CARRY_UNUSED rollover or SWEEP_TO_GOAL surplus transfer into savings_goals.
func (s *Service) CloseCycle(ctx context.Context, userID, actorType, traceID string, in CloseCycleInput) (CloseCycleResult, error) {
	period := strings.TrimSpace(in.Period)
	if period == "" {
		period = time.Now().UTC().Format("2006-01")
	}
	start, end, err := periodBounds(period)
	if err != nil {
		return CloseCycleResult{}, err
	}
	startISO := start.Format("2006-01-02T00:00:00Z")
	endISO := end.Format("2006-01-02T00:00:00Z")

	res := CloseCycleResult{
		DryRun: in.DryRun,
		Period: period,
		Items:  make([]CloseCycleItem, 0),
	}

	err = s.db.WithTx(ctx, func(tx *sql.Tx) error {
		schedules, err := listSchedulesQ(ctx, tx, userID)
		if err != nil {
			return err
		}
		for _, sc := range schedules {
			if in.BudgetID != "" && sc.ID != in.BudgetID {
				continue
			}
			// Check idempotent closure table.
			var existingID string
			var prevCarried, prevSwept, prevUnspent, prevSpent, prevCap, prevCarryIn int64
			err := tx.QueryRowContext(ctx, `
				SELECT id, cap_paise, carryover_in_paise, spent_paise, unspent_paise, carried_out_paise, swept_paise
				FROM budget_cycle_closures
				WHERE budget_id = ? AND period_key = ?
			`, sc.ID, period).Scan(&existingID, &prevCap, &prevCarryIn, &prevSpent, &prevUnspent, &prevCarried, &prevSwept)
			if err == nil {
				res.Items = append(res.Items, CloseCycleItem{
					BudgetID:        sc.ID,
					CategoryName:    sc.CategoryName,
					Period:          period,
					CapPaise:        prevCap,
					CarryoverIn:     prevCarryIn,
					SpentPaise:      prevSpent,
					UnspentPaise:    prevUnspent,
					RolloverPolicy:  sc.RolloverPolicy,
					CarriedOutPaise: prevCarried,
					SweptPaise:      prevSwept,
					SweepGoalID:     sc.SweepGoalID,
					AlreadyClosed:   true,
				})
				res.TotalSweptPaise += prevSwept
				continue
			}
			if !errors.Is(err, sql.ErrNoRows) {
				return err
			}

			spent, err := spentForBudgetQ(ctx, tx, userID, sc.CategoryID, startISO, endISO)
			if err != nil {
				return err
			}
			effectiveCap := sc.CapPaise + sc.CarryoverPaise
			unspent := effectiveCap - spent
			if unspent < 0 {
				unspent = 0
			}
			var carriedOut, swept int64
			switch sc.RolloverPolicy {
			case "CARRY_UNUSED":
				carriedOut = unspent
			case "SWEEP_TO_GOAL":
				swept = unspent
			}

			item := CloseCycleItem{
				BudgetID:        sc.ID,
				CategoryName:    sc.CategoryName,
				Period:          period,
				CapPaise:        sc.CapPaise,
				CarryoverIn:     sc.CarryoverPaise,
				SpentPaise:      spent,
				UnspentPaise:    unspent,
				RolloverPolicy:  sc.RolloverPolicy,
				CarriedOutPaise: carriedOut,
				SweptPaise:      swept,
				SweepGoalID:     sc.SweepGoalID,
			}
			res.Items = append(res.Items, item)
			res.TotalSweptPaise += swept

			if in.DryRun {
				continue
			}

			if sc.RolloverPolicy == "CARRY_UNUSED" {
				if _, err := tx.ExecContext(ctx, `UPDATE budget_schedules SET carryover_paise = ? WHERE id = ? AND user_id = ?`, carriedOut, sc.ID, userID); err != nil {
					return err
				}
			} else if sc.RolloverPolicy == "SWEEP_TO_GOAL" && swept > 0 && sc.SweepGoalID != nil {
				if err := goals.AllocateTx(ctx, tx, userID, *sc.SweepGoalID, swept); err != nil {
					return fmt.Errorf("sweep to goal %s: %w", *sc.SweepGoalID, err)
				}
				if _, err := tx.ExecContext(ctx, `UPDATE budget_schedules SET carryover_paise = 0 WHERE id = ? AND user_id = ?`, sc.ID, userID); err != nil {
					return err
				}
			} else {
				if _, err := tx.ExecContext(ctx, `UPDATE budget_schedules SET carryover_paise = 0 WHERE id = ? AND user_id = ?`, sc.ID, userID); err != nil {
					return err
				}
			}

			if _, err := tx.ExecContext(ctx, `
				INSERT INTO budget_cycle_closures (id, user_id, budget_id, period_key, cap_paise, carryover_in_paise, spent_paise, unspent_paise, rollover_policy, carried_out_paise, swept_paise, sweep_goal_id, created_at)
				VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
			`, "cls_"+uuid.NewString()[:12], userID, sc.ID, period, sc.CapPaise, sc.CarryoverPaise, spent, unspent, sc.RolloverPolicy, carriedOut, swept, sc.SweepGoalID, db.NowUTC()); err != nil {
				return err
			}
		}

		if !in.DryRun {
			return audit.RecordTx(ctx, tx, userID, actorType, "budget.close_cycle", traceID, map[string]any{
				"period":            period,
				"total_swept_paise": res.TotalSweptPaise,
				"closed_count":      len(res.Items),
			})
		}
		return nil
	})
	return res, err
}
