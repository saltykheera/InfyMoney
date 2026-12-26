"use client"

import { ChevronDown, X } from "lucide-react"
import { formatINR, type SavingsGoal, type SavingsScenarioItem } from "@/lib/api"

export function SavingsTab({
  goals,
  simCategory,
  onSimCategoryChange,
  sliderCfg,
  sliderPct,
  simNote,
  onSimNoteChange,
  simResult,
  onResetSim,
  onSaveSim,
  onNewGoal,
  onAllocateGoal,
}: {
  goals: SavingsGoal[]
  simCategory: "Snacks" | "Food Delivery" | "Shopping"
  onSimCategoryChange: (c: "Snacks" | "Food Delivery" | "Shopping") => void
  sliderCfg: {
    value: number
    min: number
    max: number
    step: number
    unit: string
    set: (n: number) => void
  }
  sliderPct: number
  simNote: string
  onSimNoteChange: (v: string) => void
  simResult: {
    items: SavingsScenarioItem[]
    total_monthly_saving_paise: number
    total_annual_saving_paise: number
  } | null
  onResetSim: () => void
  onSaveSim: () => void
  onNewGoal: () => void
  onAllocateGoal: (id: string) => void
}) {
  const allGoalsMet =
    goals.length > 0 &&
    goals.every((g) => g.current_amount_paise >= g.target_amount_paise)

  return (
    <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
      {/* Savings Simulator */}
      <section className="flex min-h-[320px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-5">
        <div className="space-y-3.5">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
                Savings Simulator
              </h2>
              <p className="mt-0.5 text-[12px] text-[#7B7A69]">
                Adjust cuts to estimate monthly and annual savings.
              </p>
            </div>
            <button
              type="button"
              onClick={onResetSim}
              aria-label="Reset simulator"
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#F5F5F2] text-[#1A1A14] hover:bg-[#EAEAE4]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          <div>
            <label className="mb-1.5 block text-[11px] font-medium text-[#1A1A14]">
              Category to Trim
            </label>
            <div className="relative">
              <select
                value={simCategory}
                onChange={(e) =>
                  onSimCategoryChange(
                    e.target.value as "Snacks" | "Food Delivery" | "Shopping"
                  )
                }
                className="h-9 w-full appearance-none rounded-[10px] bg-[#F5F5F2] px-3 pr-8 text-[12px] text-[#1A1A14] outline-none"
              >
                <option value="Snacks">Daily Snacks — ₹/day</option>
                <option value="Food Delivery">Food Delivery — ₹/week</option>
                <option value="Shopping">Monthly Shopping — ₹/month</option>
              </select>
              <ChevronDown className="pointer-events-none absolute right-2.5 top-2.5 h-4 w-4 text-[#7B7A69]" />
            </div>
          </div>

          <div>
            <div className="mb-2 flex items-baseline justify-between gap-2">
              <span className="text-[11px] font-medium text-[#1A1A14]">
                Reduction Amount
              </span>
              <span className="text-[17px] font-semibold tracking-[-0.02em] text-[#1A1A14] tabular-nums">
                ₹{sliderCfg.value}
                <span className="text-[11px] font-normal text-[#7B7A69]">
                  {sliderCfg.unit}
                </span>
              </span>
            </div>
            <input
              type="range"
              className="paisa-slider w-full"
              min={sliderCfg.min}
              max={sliderCfg.max}
              step={sliderCfg.step}
              value={sliderCfg.value}
              onChange={(e) => sliderCfg.set(Number(e.target.value))}
              style={{
                background: `linear-gradient(to right, #1A1A14 0%, #1A1A14 ${sliderPct}%, #EFEFEA ${sliderPct}%, #EFEFEA 100%)`,
              }}
            />
            <div className="mt-1.5 flex justify-between text-[10px] text-[#7B7A69] tabular-nums">
              <span>₹{sliderCfg.min} (MIN)</span>
              <span>₹{sliderCfg.max.toLocaleString("en-IN")} (MAX)</span>
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-[11px] font-medium text-[#1A1A14]">
              Projected Impact &amp; Notes
            </label>
            <div className="rounded-[12px] bg-[#F5F5F2] p-3">
              <p className="text-[13px] font-semibold text-[#1A1A14] tabular-nums">
                {simResult
                  ? `${formatINR(simResult.total_monthly_saving_paise)}/mo · ${formatINR(simResult.total_annual_saving_paise)}/yr`
                  : "Calculating..."}
              </p>
              <input
                value={simNote}
                onChange={(e) => onSimNoteChange(e.target.value)}
                placeholder="Add a note..."
                className="mt-1 w-full bg-transparent text-[12px] text-[#1A1A14] placeholder:text-[#9A998C] outline-none"
              />
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={onSaveSim}
          className="mt-4 h-9 w-full rounded-full bg-[#1A1A14] text-[12px] font-medium text-white transition-colors hover:bg-[#2C2C23]"
        >
          Save Plan
        </button>
      </section>

      {/* Savings Targets */}
      <section className="flex min-h-[320px] flex-col justify-between rounded-[20px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-5">
        <div>
          <div className="mb-3.5 flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
                Savings Targets
              </h2>
              <p className="mt-0.5 text-[12px] text-[#7B7A69]">
                Active milestones for {new Date().getFullYear()}
              </p>
            </div>
            <button
              type="button"
              onClick={onNewGoal}
              className="shrink-0 rounded-full border border-[#E5E5DF] bg-white px-3 py-1 text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
            >
              New Goal
            </button>
          </div>

          <div className="space-y-2.5">
            {goals.map((g) => {
              const pct = Math.min(100, Math.round(g.progress_bps / 100))
              return (
                <div
                  key={g.id}
                  className="rounded-[14px] bg-[#F6F6F4] p-3.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[10px] font-medium uppercase tracking-[0.06em] text-[#7B7A69]">
                      {g.name}
                    </p>
                    <button
                      type="button"
                      onClick={() => onAllocateGoal(g.id)}
                      className="text-[11px] font-medium text-[#7B7A69] hover:text-[#1A1A14]"
                    >
                      +₹1,000
                    </button>
                  </div>
                  <p className="mt-1 text-[22px] font-semibold leading-[1.15] tracking-[-0.03em] text-[#1A1A14] tabular-nums">
                    {formatINR(g.target_amount_paise)}
                  </p>
                  <div className="mt-2.5 h-[6px] w-full overflow-hidden rounded-full bg-[#E8E7E1]">
                    <div
                      className="h-full rounded-full bg-[#1A1A14] transition-all"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px]">
                    <span className="text-[#7B7A69]">{pct}% achieved</span>
                    <span className="font-semibold text-[#1A1A14] tabular-nums">
                      {formatINR(g.current_amount_paise)}
                    </span>
                  </div>
                </div>
              )
            })}

            {goals.length === 0 && (
              <div className="rounded-[14px] bg-[#F6F6F4] p-4 text-[12px] text-[#7B7A69]">
                No savings goals yet. Tap New Goal to add your first target.
              </div>
            )}
          </div>
        </div>

        <p className="mt-3.5 text-[11px] text-[#7B7A69]">
          {goals.length === 0
            ? "Create a goal to track progress."
            : allGoalsMet
              ? "All targets achieved for this year."
              : "You have not met your targets for this year."}
        </p>
      </section>
    </div>
  )
}
