"use client"

import {
  formatINR,
  type BudgetStatusReport,
  type Insight,
  type SafeToSpend,
} from "@/lib/api"

export function SummaryBento({
  safe,
  budgets,
  todaySpent,
  nextCycleLabel,
  activityBars,
  insights,
  onCloseCycle,
}: {
  safe: SafeToSpend | null
  budgets: BudgetStatusReport | null
  todaySpent: number
  nextCycleLabel: string
  activityBars: Array<{ label: string; pct: number; active: boolean }>
  insights: Insight[]
  onCloseCycle: () => void
}) {
  return (
    <div className="space-y-3.5">
      <div className="grid grid-cols-2 gap-3 sm:gap-3.5 md:grid-cols-12">
        {/* Safe to Spend */}
        <div className="col-span-1 flex min-h-[126px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-3.5 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:min-h-[132px] sm:p-4 md:col-span-3">
          <div>
            <p className="text-[12px] font-normal text-[#7B7A69]">
              Safe to Spend
            </p>
            <p className="mt-1 text-[21px] font-semibold leading-[1.15] tracking-[-0.03em] text-[#1A1A14] tabular-nums sm:text-[23px]">
              {safe ? formatINR(safe.safe_to_spend_paise) : "₹0"}
            </p>
          </div>
          <p className="text-[11px] leading-[1.35] text-[#7B7A69] tabular-nums sm:text-[12px]">
            {budgets && budgets.total_cap_paise > 0
              ? `${formatINR(budgets.total_remaining_paise)} Budget Left`
              : `${formatINR(todaySpent)} Spent Today`}
          </p>
        </div>

        {/* Next Cycle */}
        <div className="col-span-1 flex min-h-[126px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-3.5 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:min-h-[132px] sm:p-4 md:col-span-3">
          <div>
            <p className="text-[12px] font-normal text-[#7B7A69]">Next Cycle</p>
            <p className="mt-1 text-[22px] font-semibold leading-[1.15] tracking-[-0.03em] text-[#1A1A14] sm:text-[24px]">
              {nextCycleLabel}
            </p>
          </div>
          <button
            type="button"
            onClick={onCloseCycle}
            className="h-8 w-full touch-manipulation rounded-full border border-[#E5E5DF] bg-white text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
          >
            Close Cycle
          </button>
        </div>

        {/* Yearly Activity */}
        <div className="col-span-2 flex min-h-[132px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-3.5 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-4 md:col-span-6">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[12px] font-normal text-[#7B7A69]">
              Yearly Activity
            </p>
            <span className="rounded-full bg-[#F5F5F2] px-2.5 py-0.5 text-[11px] font-medium text-[#1A1A14] tabular-nums">
              {safe ? `${formatINR(safe.safe_per_day_paise)} Daily Safe` : "₹0 Daily"}
            </span>
          </div>
          <div className="mt-2.5 flex h-[64px] items-end justify-between gap-2">
            {activityBars.map((b, i) => (
              <div
                key={`${b.label}-${i}`}
                className="flex h-full flex-1 flex-col items-center justify-end gap-1.5"
              >
                <div
                  className={`w-full rounded-t-[4px] rounded-b-[1px] transition-all ${
                    b.active ? "bg-[#1A1A14]" : "bg-[#7D7C6B]"
                  }`}
                  style={{ height: `${Math.max(16, b.pct * 0.72)}%` }}
                />
                <span className="text-[10px] text-[#7B7A69]">{b.label}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {insights.length > 0 && (
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
          {insights.slice(0, 2).map((ins, i) => (
            <div
              key={`${ins.title}-${i}`}
              className="rounded-[18px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)]"
            >
              <p className="text-[10px] font-medium uppercase tracking-[0.06em] text-[#7B7A69]">
                {ins.title}
              </p>
              <p className="mt-1 text-[13px] text-[#1A1A14]">{ins.message}</p>
              <p className="mt-1 text-[12px] text-[#7B7A69]">→ {ins.action}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
