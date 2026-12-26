"use client"

import { AlertTriangle } from "lucide-react"
import { formatINR, type BudgetStatusReport } from "@/lib/api"

export function SpendingBudgetsTab({
  historyBars,
  hasCategoryData,
  dailyBurn,
  budgets,
  onSetBudget,
  onCloseCycle,
}: {
  historyBars: Array<{ label: string; pct: number; value: number }>
  hasCategoryData: boolean
  dailyBurn: number
  budgets: BudgetStatusReport | null
  onSetBudget: () => void
  onCloseCycle: () => void
}) {
  return (
    <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
      {/* Spending History */}
      <section className="flex min-h-[320px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-5">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
            Spending History
          </h2>
          <p className="mt-0.5 text-[12px] text-[#7B7A69]">
            {hasCategoryData
              ? "Top categories this month"
              : "Last 6 months of activity"}
          </p>

          <div className="mt-5 flex h-[118px] items-end justify-between gap-2.5">
            {historyBars.map((b, i) => (
              <div
                key={`${b.label}-${i}`}
                className="flex h-full flex-1 flex-col items-center justify-end gap-1.5"
              >
                <div
                  className="w-full rounded-t-[5px] rounded-b-[1px] bg-[#7D7C6B]"
                  style={{ height: `${b.pct * 0.8}%` }}
                />
                <span className="truncate text-[10px] text-[#7B7A69]">
                  {b.label}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="mt-4 space-y-3">
          <div className="grid grid-cols-2 gap-2.5">
            <div className="rounded-[14px] bg-[#F6F6F4] p-3">
              <p className="text-[10px] font-medium uppercase tracking-[0.06em] text-[#7B7A69]">
                DAILY BURN
              </p>
              <p className="mt-1 text-[14px] font-semibold text-[#1A1A14] tabular-nums">
                {formatINR(dailyBurn)}
              </p>
              <p className="text-[11px] text-[#7B7A69]">This month avg</p>
            </div>
            <div className="rounded-[14px] bg-[#F6F6F4] p-3">
              <p className="text-[10px] font-medium uppercase tracking-[0.06em] text-[#7B7A69]">
                BUDGET PLAN
              </p>
              <p className="mt-1 text-[14px] font-semibold text-[#1A1A14]">
                {budgets && budgets.items.length > 0 ? "Active" : "Unset"}
              </p>
              <p className="text-[11px] text-[#7B7A69]">
                {budgets?.items.length ?? 0} schedule
                {budgets?.items.length === 1 ? "" : "s"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onSetBudget}
            className="h-9 w-full rounded-full bg-[#1A1A14] text-[12px] font-medium text-white transition-colors hover:bg-[#2C2C23]"
          >
            Set Budget Cap
          </button>
        </div>
      </section>

      {/* Active Budgets */}
      <section className="flex min-h-[320px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-5">
        <div>
          <div className="mb-3.5 flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
                Active Budgets
              </h2>
              <p className="mt-0.5 text-[12px] text-[#7B7A69]">
                Caps, burn rate, and rollover rules
              </p>
            </div>
            <button
              type="button"
              onClick={onSetBudget}
              className="shrink-0 rounded-full border border-[#E5E5DF] bg-white px-3 py-1 text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
            >
              New Budget
            </button>
          </div>

          <div className="space-y-2.5">
            {budgets?.items.map((b) => {
              const pct = Math.min(100, Math.round(b.utilization_bps / 100))
              return (
                <div
                  key={b.budget_id}
                  className="rounded-[14px] bg-[#F6F6F4] p-3.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[10px] font-medium uppercase tracking-[0.06em] text-[#7B7A69]">
                      {b.category_name} · {b.enforcement}
                    </p>
                    <span className="text-[10px] text-[#7B7A69]">
                      {b.rollover_policy}
                      {b.cycle_closed ? " · CLOSED" : ""}
                    </span>
                  </div>
                  <p className="mt-1 text-[18px] font-semibold tracking-[-0.02em] text-[#1A1A14] tabular-nums">
                    {formatINR(b.spent_paise)}{" "}
                    <span className="text-[12px] font-normal text-[#7B7A69]">
                      / {formatINR(b.allocated_cap_paise)}
                    </span>
                  </p>
                  <div className="mt-2 h-[6px] w-full overflow-hidden rounded-full bg-[#E8E7E1]">
                    <div
                      className={`h-full rounded-full ${
                        b.overspent ? "bg-red-500" : "bg-[#1A1A14]"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-[#7B7A69] tabular-nums">
                    <span>Burn {formatINR(b.burn_rate_per_day_paise)}/day</span>
                    <span>
                      {formatINR(b.remaining_daily_allowance_paise)}/day left
                    </span>
                  </div>
                  {b.drift_alert && (
                    <p className="mt-1.5 flex items-center gap-1 text-[11px] text-amber-700">
                      <AlertTriangle className="h-3 w-3" />
                      Projected {formatINR(b.projected_spend_paise)}
                    </p>
                  )}
                </div>
              )
            })}
            {(!budgets || budgets.items.length === 0) && (
              <div className="rounded-[14px] bg-[#F6F6F4] p-4 text-[12px] text-[#7B7A69]">
                No budget schedules set yet. Click New Budget to add a monthly
                cap.
              </div>
            )}
          </div>
        </div>

        <button
          type="button"
          onClick={onCloseCycle}
          className="mt-4 h-9 w-full rounded-full border border-[#E5E5DF] bg-white text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
        >
          Close Cycle &amp; Apply Rollover/Sweep
        </button>
      </section>
    </div>
  )
}
