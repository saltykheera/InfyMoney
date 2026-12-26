"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import Link from "next/link"
import { Plus, X } from "lucide-react"
import { SummaryBento } from "@/components/dashboard/summary-bento"
import { TransactionsCard } from "@/components/dashboard/transactions-card"
import { SpendingBudgetsTab } from "@/components/dashboard/spending-card"
import { SavingsTab } from "@/components/dashboard/savings-cards"
import {
  formatINR,
  moneyApi,
  rupeesToPaise,
  type Account,
  type BudgetStatusReport,
  type Category,
  type Insight,
  type PeriodSummary,
  type SafeToSpend,
  type SavingsGoal,
  type SavingsScenarioItem,
  type Transaction,
} from "@/lib/api"

type TabId = "overview" | "transactions" | "budgets" | "savings"
type ActiveModal = null | "add-tx" | "add-budget" | "add-goal"

const TABS: Array<{ id: TabId; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "transactions", label: "Transactions" },
  { id: "budgets", label: "Spending & Budgets" },
  { id: "savings", label: "Savings" },
]

export default function DashboardPage() {
  const [tab, setTab] = useState<TabId>("overview")
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const [modal, setModal] = useState<ActiveModal>(null)

  const [accounts, setAccounts] = useState<Account[]>([])
  const [categories, setCategories] = useState<Category[]>([])
  const [txs, setTxs] = useState<Transaction[]>([])
  const [safe, setSafe] = useState<SafeToSpend | null>(null)
  const [todaySpent, setTodaySpent] = useState(0)
  const [period, setPeriod] = useState<PeriodSummary | null>(null)
  const [budgets, setBudgets] = useState<BudgetStatusReport | null>(null)
  const [goals, setGoals] = useState<SavingsGoal[]>([])
  const [insights, setInsights] = useState<Insight[]>([])
  const [searchQ, setSearchQ] = useState("")

  // Forms
  const [txDesc, setTxDesc] = useState("")
  const [txRupees, setTxRupees] = useState("")
  const [txType, setTxType] = useState<"EXPENSE" | "INCOME">("EXPENSE")
  const [txCatId, setTxCatId] = useState("")
  const [txAccId, setTxAccId] = useState("")

  const [budCapRupees, setBudCapRupees] = useState("12000")
  const [budCatId, setBudCatId] = useState("")
  const [budEnf, setBudEnf] = useState<"SOFT" | "HARD">("SOFT")
  const [budRollover, setBudRollover] = useState<
    "NONE" | "CARRY_UNUSED" | "SWEEP_TO_GOAL"
  >("NONE")
  const [budSweepGoalId, setBudSweepGoalId] = useState("")

  const [goalName, setGoalName] = useState("")
  const [goalTarget, setGoalTarget] = useState("60000")
  const [goalCurrent, setGoalCurrent] = useState("18000")
  const [goalDate, setGoalDate] = useState("")

  // Simulator
  const [simCategory, setSimCategory] = useState<
    "Snacks" | "Food Delivery" | "Shopping"
  >("Snacks")
  const [snackCut, setSnackCut] = useState(50)
  const [deliveryCut, setDeliveryCut] = useState(400)
  const [shoppingCut, setShoppingCut] = useState(500)
  const [simNote, setSimNote] = useState("")
  const [simResult, setSimResult] = useState<{
    items: SavingsScenarioItem[]
    total_monthly_saving_paise: number
    total_annual_saving_paise: number
  } | null>(null)

  const todayISO = new Date().toISOString().slice(0, 10)
  const monthStartISO = todayISO.slice(0, 8) + "01"
  const monthKey = todayISO.slice(0, 7)

  const nextCycleLabel = useMemo(() => {
    const d = new Date()
    const next = new Date(d.getFullYear(), d.getMonth() + 1, 1)
    return next.toLocaleDateString("en-IN", { day: "numeric", month: "short" })
  }, [])

  const loadAll = useCallback(async () => {
    setError(null)
    try {
      const [
        accRes,
        catRes,
        txRes,
        safeRes,
        dayRes,
        perRes,
        budRes,
        goalRes,
        insRes,
      ] = await Promise.all([
        moneyApi.getAccounts(),
        moneyApi.getCategories(),
        moneyApi.getTransactions({ q: searchQ || undefined, limit: 50 }),
        moneyApi.getSafeToSpend(),
        moneyApi.getDailySummary(todayISO),
        moneyApi.getPeriodSummary(monthStartISO, todayISO),
        moneyApi.getBudgetStatus(monthKey),
        moneyApi.getGoals(),
        moneyApi.getInsights(),
      ])
      setAccounts(accRes.accounts)
      setCategories(catRes.categories)
      if (!txAccId && accRes.accounts.length > 0) setTxAccId(accRes.accounts[0].id)
      if (!txCatId && catRes.categories.length > 0)
        setTxCatId(catRes.categories[0].id)
      setTxs(txRes.transactions)
      setSafe(safeRes)
      setTodaySpent(dayRes.total_spent_paise)
      setPeriod(perRes)
      setBudgets(budRes)
      setGoals(goalRes.goals)
      setInsights(insRes.insights)
    } catch (e) {
      setError(
        e instanceof Error
          ? `${e.message} (ensure money-backend is running on port 8080)`
          : "Failed to load dashboard"
      )
    }
  }, [monthKey, monthStartISO, searchQ, todayISO, txAccId, txCatId])

  useEffect(() => {
    loadAll()
  }, [loadAll])

  useEffect(() => {
    const items: SavingsScenarioItem[] = [
      {
        category_name: "Snacks",
        reduction_paise: snackCut * 100,
        frequency: "DAILY",
      },
      {
        category_name: "Food Delivery",
        reduction_paise: deliveryCut * 100,
        frequency: "WEEKLY",
      },
      {
        category_name: "Shopping",
        reduction_paise: shoppingCut * 100,
        frequency: "MONTHLY",
      },
    ]
    moneyApi.simulateSavings(items).then(setSimResult).catch(() => {})
  }, [snackCut, deliveryCut, shoppingCut])

  const sliderCfg =
    simCategory === "Snacks"
      ? {
          value: snackCut,
          min: 0,
          max: 300,
          step: 10,
          unit: "/day",
          set: setSnackCut,
        }
      : simCategory === "Food Delivery"
        ? {
            value: deliveryCut,
            min: 0,
            max: 2000,
            step: 50,
            unit: "/week",
            set: setDeliveryCut,
          }
        : {
            value: shoppingCut,
            min: 0,
            max: 5000,
            step: 100,
            unit: "/mo",
            set: setShoppingCut,
          }

  const sliderPct =
    ((sliderCfg.value - sliderCfg.min) / (sliderCfg.max - sliderCfg.min)) * 100

  const historyBars = useMemo(() => {
    if (period && period.by_category.length > 0) {
      const top = period.by_category.slice(0, 6)
      const maxVal = Math.max(...top.map((c) => c.total_paise), 1)
      return top.map((c) => ({
        label: c.category_name.slice(0, 5),
        pct: Math.max(18, Math.round((c.total_paise / maxVal) * 100)),
        value: c.total_paise,
      }))
    }
    return ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].map((l, i) => ({
      label: l,
      pct: 24 + (i % 3) * 8,
      value: 0,
    }))
  }, [period])

  const activityBars = useMemo(() => {
    const letters = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]
    const monthIdx = new Date().getMonth()
    const base = period?.total_spent_paise ?? 0
    return letters.map((l, i) => {
      if (i === monthIdx && base > 0) return { label: l, pct: 92, active: true }
      const seed = [42, 66, 36, 72, 48, 56, 78, 42, 62, 82, 46, 88][i]
      return { label: l, pct: seed, active: false }
    })
  }, [period])

  const dailyBurn = useMemo(() => {
    const day = Math.max(1, new Date().getDate())
    return Math.round((period?.total_spent_paise ?? 0) / day)
  }, [period])

  const handleAddTx = async (e: React.FormEvent) => {
    e.preventDefault()
    const amount_paise = rupeesToPaise(txRupees)
    if (!amount_paise || !txAccId) return
    try {
      const res = await moneyApi.createTransaction({
        tx_type: txType,
        account_id: txAccId,
        category_id: txCatId || undefined,
        counterparty: txDesc || txType,
        total_amount_paise: amount_paise,
        occurred_at: todayISO,
        note: txDesc,
      })
      setTxDesc("")
      setTxRupees("")
      setModal(null)
      setToast(
        res.warnings?.length
          ? `Saved with warning: ${res.warnings[0]}`
          : "Transaction saved."
      )
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Failed to save")
    }
  }

  const handleReverse = async (id: string) => {
    try {
      await moneyApi.reverseTransaction(id, "Reversed from dashboard")
      setToast("Created immutable REVERSAL entry.")
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Reverse failed")
    }
  }

  const handleAddBudget = async (e: React.FormEvent) => {
    e.preventDefault()
    const cap_paise = rupeesToPaise(budCapRupees)
    if (!cap_paise) return
    try {
      await moneyApi.createBudget({
        category_id: budCatId || null,
        cadence: "MONTHLY",
        cap_paise,
        enforcement: budEnf,
        rollover_policy: budRollover,
        sweep_goal_id:
          budRollover === "SWEEP_TO_GOAL" ? budSweepGoalId || null : null,
      })
      setModal(null)
      setToast("Budget schedule created.")
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Failed to create budget")
    }
  }

  const handleCloseCycle = async () => {
    try {
      const res = await moneyApi.closeBudgetCycle(monthKey, false)
      setToast(
        `Closed ${monthKey} cycle. Swept ${formatINR(res.total_swept_paise)} to goals.`
      )
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Close cycle failed")
    }
  }

  const handleAddGoal = async (e: React.FormEvent) => {
    e.preventDefault()
    const target_amount_paise = rupeesToPaise(goalTarget)
    const current_amount_paise = Math.max(
      0,
      Math.round((parseFloat(goalCurrent) || 0) * 100)
    )
    if (!goalName.trim() || !target_amount_paise) return
    try {
      await moneyApi.createGoal({
        name: goalName.trim(),
        target_amount_paise,
        current_amount_paise,
        target_date: goalDate || undefined,
      })
      setGoalName("")
      setModal(null)
      setToast("Savings goal created.")
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Failed to create goal")
    }
  }

  const handleAllocateGoal = async (id: string) => {
    try {
      await moneyApi.allocateGoal(id, 100000)
      setToast("Allocated ₹1,000 to goal.")
      await loadAll()
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Allocate failed")
    }
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-[max(0.75rem,env(safe-area-inset-top))] sm:px-6 sm:py-5">
      <div className="mx-auto max-w-[960px] space-y-3.5 sm:space-y-4">
        {/* Mobile-first header + horizontally scrollable pill tabs */}
        <div className="flex flex-col gap-2.5 md:flex-row md:items-center md:justify-between">
          <div className="flex items-center justify-between gap-2 md:justify-start">
            <Link
              href="/"
              className="shrink-0 rounded-full border border-[#E5E5DF] bg-white px-3 py-1.5 text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
            >
              ← Voice
            </Link>
            <button
              type="button"
              onClick={() => setModal("add-tx")}
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#1A1A14] px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-[#2C2C23] md:hidden"
            >
              <Plus className="h-3 w-3" />
              Add
            </button>
          </div>

          <div
            role="tablist"
            aria-label="Dashboard sections"
            className="no-scrollbar flex w-full items-center gap-0.5 overflow-x-auto rounded-full border border-[#EAEAE6] bg-[#EEEDE8] p-0.5 md:w-auto"
          >
            {TABS.map((t) => {
              const active = tab === t.id
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(t.id)}
                  className={`shrink-0 whitespace-nowrap rounded-full px-3 py-1.5 text-[12px] font-medium transition-all ${
                    active
                      ? "bg-white text-[#1A1A14] shadow-[0_1px_2px_rgba(24,24,20,0.06)]"
                      : "text-[#7B7A69] hover:text-[#1A1A14]"
                  }`}
                >
                  {t.label}
                </button>
              )
            })}
          </div>

          <button
            type="button"
            onClick={() => setModal("add-tx")}
            className="hidden shrink-0 items-center gap-1 rounded-full bg-[#1A1A14] px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-[#2C2C23] md:inline-flex"
          >
            <Plus className="h-3 w-3" />
            Add Expense
          </button>
        </div>

        {error && (
          <div className="rounded-[20px] border border-red-200 bg-red-50 px-5 py-3 text-[13px] text-red-700">
            {error}
          </div>
        )}
        {toast && (
          <div className="flex items-center justify-between rounded-[20px] border border-[#E5E5DF] bg-white px-5 py-3 text-[13px] text-[#1A1A14] shadow-[0_1px_2px_rgba(24,24,20,0.03)]">
            <span>{toast}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="text-[#7B7A69] hover:text-[#1A1A14]"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* Active Tab Panel */}
        {tab === "overview" && (
          <SummaryBento
            safe={safe}
            budgets={budgets}
            todaySpent={todaySpent}
            nextCycleLabel={nextCycleLabel}
            activityBars={activityBars}
            insights={insights}
            onCloseCycle={handleCloseCycle}
          />
        )}

        {tab === "transactions" && (
          <TransactionsCard
            txs={txs}
            searchQ={searchQ}
            onSearchChange={setSearchQ}
            onReverse={handleReverse}
            onAddTx={() => setModal("add-tx")}
          />
        )}

        {tab === "budgets" && (
          <SpendingBudgetsTab
            historyBars={historyBars}
            hasCategoryData={Boolean(period && period.by_category.length > 0)}
            dailyBurn={dailyBurn}
            budgets={budgets}
            onSetBudget={() => setModal("add-budget")}
            onCloseCycle={handleCloseCycle}
          />
        )}

        {tab === "savings" && (
          <SavingsTab
            goals={goals}
            simCategory={simCategory}
            onSimCategoryChange={setSimCategory}
            sliderCfg={sliderCfg}
            sliderPct={sliderPct}
            simNote={simNote}
            onSimNoteChange={setSimNote}
            simResult={simResult}
            onResetSim={() => {
              setSnackCut(0)
              setDeliveryCut(0)
              setShoppingCut(0)
            }}
            onSaveSim={() =>
              setToast(
                simResult
                  ? `Savings plan saves ${formatINR(simResult.total_monthly_saving_paise)}/month (${formatINR(simResult.total_annual_saving_paise)}/year).`
                  : "Plan updated."
              )
            }
            onNewGoal={() => setModal("add-goal")}
            onAllocateGoal={handleAllocateGoal}
          />
        )}
      </div>

      {/* Modal: Bottom sheet on mobile, centered card on sm+ */}
      {modal && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-[#1A1A14]/30 p-0 backdrop-blur-[2px] sm:items-center sm:p-4"
          onClick={() => setModal(null)}
        >
          <div
            className="max-h-[90dvh] w-full max-w-lg overflow-y-auto rounded-t-[24px] border border-[#EAEAE6] bg-white p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] shadow-xl sm:rounded-[28px] sm:p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-4 flex items-center justify-between">
              <h3 className="text-[18px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
                {modal === "add-tx"
                  ? "Add Transaction"
                  : modal === "add-budget"
                    ? "New Budget Schedule"
                    : "New Savings Goal"}
              </h3>
              <button
                type="button"
                onClick={() => setModal(null)}
                className="flex h-8 w-8 items-center justify-center rounded-full bg-[#F5F5F2] text-[#1A1A14]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {modal === "add-tx" && (
              <form onSubmit={handleAddTx} className="space-y-3">
                <input
                  placeholder="Description"
                  value={txDesc}
                  onChange={(e) => setTxDesc(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] outline-none"
                />
                <input
                  type="number"
                  min="1"
                  placeholder="Amount (₹)"
                  value={txRupees}
                  onChange={(e) => setTxRupees(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] tabular-nums outline-none"
                />
                <div className="grid grid-cols-2 gap-3">
                  <select
                    value={txType}
                    onChange={(e) =>
                      setTxType(e.target.value as "EXPENSE" | "INCOME")
                    }
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                  >
                    <option value="EXPENSE">Expense</option>
                    <option value="INCOME">Income</option>
                  </select>
                  <select
                    value={txAccId}
                    onChange={(e) => setTxAccId(e.target.value)}
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                  >
                    {accounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </div>
                <select
                  value={txCatId}
                  onChange={(e) => setTxCatId(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                >
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  className="h-11 w-full rounded-full bg-[#1A1A14] text-[14px] font-medium text-white"
                >
                  Save Transaction
                </button>
              </form>
            )}

            {modal === "add-budget" && (
              <form onSubmit={handleAddBudget} className="space-y-3">
                <select
                  value={budCatId}
                  onChange={(e) => setBudCatId(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                >
                  <option value="">Overall Monthly</option>
                  {categories
                    .filter((c) => c.kind === "EXPENSE")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                </select>
                <input
                  type="number"
                  min="1"
                  placeholder="Monthly cap (₹)"
                  value={budCapRupees}
                  onChange={(e) => setBudCapRupees(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] tabular-nums outline-none"
                />
                <div className="grid grid-cols-2 gap-3">
                  <select
                    value={budEnf}
                    onChange={(e) =>
                      setBudEnf(e.target.value as "SOFT" | "HARD")
                    }
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                  >
                    <option value="SOFT">Soft Cap</option>
                    <option value="HARD">Hard Cap</option>
                  </select>
                  <select
                    value={budRollover}
                    onChange={(e) =>
                      setBudRollover(
                        e.target.value as
                          | "NONE"
                          | "CARRY_UNUSED"
                          | "SWEEP_TO_GOAL"
                      )
                    }
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                  >
                    <option value="NONE">No Rollover</option>
                    <option value="CARRY_UNUSED">Carry Unused</option>
                    <option value="SWEEP_TO_GOAL">Sweep to Goal</option>
                  </select>
                </div>
                {budRollover === "SWEEP_TO_GOAL" && (
                  <select
                    value={budSweepGoalId}
                    onChange={(e) => setBudSweepGoalId(e.target.value)}
                    className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-3 text-[14px] outline-none"
                  >
                    <option value="">Select goal for sweep</option>
                    {goals.map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.name}
                      </option>
                    ))}
                  </select>
                )}
                <button
                  type="submit"
                  className="h-11 w-full rounded-full bg-[#1A1A14] text-[14px] font-medium text-white"
                >
                  Create Budget
                </button>
              </form>
            )}

            {modal === "add-goal" && (
              <form onSubmit={handleAddGoal} className="space-y-3">
                <input
                  placeholder="Goal name (e.g. Retirement, Laptop)"
                  value={goalName}
                  onChange={(e) => setGoalName(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] outline-none"
                />
                <div className="grid grid-cols-2 gap-3">
                  <input
                    type="number"
                    placeholder="Target (₹)"
                    value={goalTarget}
                    onChange={(e) => setGoalTarget(e.target.value)}
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] tabular-nums outline-none"
                  />
                  <input
                    type="number"
                    placeholder="Saved (₹)"
                    value={goalCurrent}
                    onChange={(e) => setGoalCurrent(e.target.value)}
                    className="h-11 rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] tabular-nums outline-none"
                  />
                </div>
                <input
                  type="date"
                  value={goalDate}
                  onChange={(e) => setGoalDate(e.target.value)}
                  className="h-11 w-full rounded-[14px] bg-[#F5F5F2] px-4 text-[14px] outline-none"
                />
                <button
                  type="submit"
                  className="h-11 w-full rounded-full bg-[#1A1A14] text-[14px] font-medium text-white"
                >
                  Create Goal
                </button>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
