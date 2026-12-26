export const MONEY_API_URL =
  process.env.NEXT_PUBLIC_MONEY_API_URL || "http://localhost:8080"
export const MONEY_API_TOKEN =
  process.env.NEXT_PUBLIC_MONEY_API_TOKEN || "dev-paisa-token"
export const VOICE_SERVER_URL =
  process.env.NEXT_PUBLIC_VOICE_SERVER_URL || "http://localhost:8000"

export function getVoiceWsUrl(language: string): string {
  const base = VOICE_SERVER_URL.replace(/^http/, "ws").replace(/\/$/, "")
  return `${base}/ws/voice?language=${encodeURIComponent(language)}`
}

export function getSuchiWsUrl(language: string): string {
  const base = VOICE_SERVER_URL.replace(/^http/, "ws").replace(/\/$/, "")
  return `${base}/ws/suchi?language=${encodeURIComponent(language)}`
}

export function formatINR(paise: number | undefined | null): string {
  const val = (paise ?? 0) / 100
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: val % 1 === 0 ? 0 : 2,
  }).format(val)
}

export function rupeesToPaise(rupees: string | number): number {
  const n = typeof rupees === "number" ? rupees : parseFloat(rupees)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.round(n * 100)
}

async function moneyFetch<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${MONEY_API_TOKEN}`,
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  }
  const resp = await fetch(`${MONEY_API_URL}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    const msg =
      data?.error?.message || data?.detail || `Request failed (${resp.status})`
    throw new Error(msg)
  }
  return data as T
}

export type Account = {
  id: string
  name: string
  type: "CASH" | "BANK" | "UPI" | "INVESTMENT" | "VIRTUAL_GOAL"
  currency: string
  is_active: boolean
  balance_paise: number
}

export type Category = {
  id: string
  name: string
  kind: "EXPENSE" | "INCOME" | "ASSET"
}

export type Transaction = {
  id: string
  tx_type: string
  account_id: string
  account_name?: string
  category_id?: string
  category_name?: string
  counterparty: string
  total_amount_paise: number
  occurred_at: string
  note: string
  source: string
  reverses_tx_id?: string
  is_reversed: boolean
}

export type DraftExpense = {
  description: string
  amount_paise: number
  category: string
  tx_type: "EXPENSE" | "INCOME"
  payment_method: "UPI" | "CASH" | "BANK" | null
  occurred_at: string
  confidence?: string
  notes?: string
  flagged_unclear?: string[]
}

export type SafeToSpend = {
  liquid_balance_paise: number
  total_budget_remaining_paise: number
  required_goal_monthly_paise: number
  safe_to_spend_paise: number
  safe_per_day_paise: number
  days_remaining_in_month: number
  currency: string
  missing_inputs: string[]
  note: string
}

export type BudgetStatusItem = {
  budget_id: string
  category_id?: string
  category_name: string
  cadence: string
  enforcement: "SOFT" | "HARD"
  rollover_policy: "NONE" | "CARRY_UNUSED" | "SWEEP_TO_GOAL"
  sweep_goal_id?: string
  period: string
  allocated_cap_paise: number
  base_cap_paise: number
  carryover_in_paise: number
  spent_paise: number
  remaining_paise: number
  utilization_bps: number
  burn_rate_per_day_paise: number
  remaining_daily_allowance_paise: number
  projected_spend_paise: number
  drift_alert: boolean
  overspent: boolean
  cycle_closed: boolean
}

export type BudgetStatusReport = {
  period: string
  total_cap_paise: number
  total_spent_paise: number
  total_remaining_paise: number
  items: BudgetStatusItem[]
}

export type SavingsGoal = {
  id: string
  name: string
  target_amount_paise: number
  current_amount_paise: number
  remaining_paise: number
  progress_bps: number
  target_date?: string
  expected_apr_bps: number
}

export type Insight = {
  title: string
  message: string
  category?: string
  amount_paise: number
  date_range: string
  action: string
}

export type PeriodSummary = {
  from: string
  to: string
  total_spent_paise: number
  total_earned_paise: number
  net_cashflow_paise: number
  prev_period_spent_paise: number
  spent_delta_paise: number
  tx_count: number
  by_category: Array<{
    category_id: string
    category_name: string
    total_paise: number
    tx_count: number
  }>
}

export type SavingsScenarioItem = {
  category_name: string
  reduction_paise: number
  frequency: "DAILY" | "WEEKLY" | "MONTHLY"
  baseline_monthly_paise?: number
  monthly_saving_paise?: number
  annual_saving_paise?: number
  exceeds_baseline?: boolean
  warning?: string
}

export const moneyApi = {
  getAccounts: () =>
    moneyFetch<{ accounts: Account[] }>("/v1/accounts?bootstrap=true"),
  getCategories: () => moneyFetch<{ categories: Category[] }>("/v1/categories"),
  getTransactions: (params?: { q?: string; tx_type?: string; limit?: number }) => {
    const sp = new URLSearchParams()
    if (params?.q) sp.set("q", params.q)
    if (params?.tx_type) sp.set("tx_type", params.tx_type)
    if (params?.limit) sp.set("limit", String(params.limit))
    return moneyFetch<{ transactions: Transaction[] }>(
      `/v1/transactions?${sp.toString()}`
    )
  },
  createTransaction: (body: {
    tx_type: string
    account_id: string
    category_id?: string
    counterparty: string
    total_amount_paise: number
    occurred_at?: string
    note?: string
    dry_run?: boolean
  }) =>
    moneyFetch<{
      dry_run: boolean
      transaction: Transaction
      warnings: string[]
    }>("/v1/transactions", {
      method: "POST",
      headers: { "Idempotency-Key": `ui-${Date.now()}-${Math.random()}` },
      body: JSON.stringify(body),
    }),
  reverseTransaction: (id: string, reason = "Reversed from dashboard") =>
    moneyFetch<Transaction>(`/v1/transactions/${id}/reverse`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  getDailySummary: (date: string) =>
    moneyFetch<{
      total_spent_paise: number
      total_earned_paise: number
      net_cashflow_paise: number
    }>(`/v1/summary/daily?date=${encodeURIComponent(date)}`),
  getPeriodSummary: (from: string, to: string) =>
    moneyFetch<PeriodSummary>(
      `/v1/summary/period?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`
    ),
  getSafeToSpend: () => moneyFetch<SafeToSpend>("/v1/safe-to-spend"),
  getBudgetStatus: (period?: string) =>
    moneyFetch<BudgetStatusReport>(
      `/v1/budgets/status${period ? `?period=${encodeURIComponent(period)}` : ""}`
    ),
  createBudget: (body: {
    category_id?: string | null
    cadence: "MONTHLY" | "WEEKLY"
    cap_paise: number
    enforcement: "SOFT" | "HARD"
    rollover_policy: "NONE" | "CARRY_UNUSED" | "SWEEP_TO_GOAL"
    sweep_goal_id?: string | null
  }) =>
    moneyFetch("/v1/budgets", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  closeBudgetCycle: (period: string, dry_run = false) =>
    moneyFetch<{ dry_run: boolean; total_swept_paise: number; items: unknown[] }>(
      "/v1/budgets/close-cycle",
      { method: "POST", body: JSON.stringify({ period, dry_run }) }
    ),
  getGoals: () => moneyFetch<{ goals: SavingsGoal[] }>("/v1/goals"),
  createGoal: (body: {
    name: string
    target_amount_paise: number
    current_amount_paise: number
    target_date?: string
    expected_apr_bps?: number
  }) =>
    moneyFetch<SavingsGoal>("/v1/goals", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  allocateGoal: (id: string, amount_paise: number) =>
    moneyFetch(`/v1/goals/${id}/allocate`, {
      method: "POST",
      body: JSON.stringify({ amount_paise }),
    }),
  simulateGoal: (body: {
    target_amount_paise: number
    current_amount_paise: number
    target_date?: string
    planned_monthly_paise?: number
    expected_apr_bps?: number
    missed_periods?: number
  }) =>
    moneyFetch<{
      required_monthly_paise: number
      catch_up_delta_paise: number
      projected_completion_date?: string
      projected_months_to_target: number
      assumptions: string
    }>("/v1/goals/simulate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getInsights: () => moneyFetch<{ insights: Insight[] }>("/v1/insights"),
  simulateSavings: (items: SavingsScenarioItem[]) =>
    moneyFetch<{
      items: SavingsScenarioItem[]
      total_monthly_saving_paise: number
      total_annual_saving_paise: number
      assumptions: string
    }>("/v1/savings/simulate", {
      method: "POST",
      body: JSON.stringify({ items }),
    }),
}

export const voiceApi = {
  chat: async (
    message: string,
    language?: string,
    includeAudio = false,
    sessionId = "default"
  ) => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        language,
        include_audio: includeAudio,
        session_id: sessionId,
      }),
    })
    if (!resp.ok) throw new Error(`Voice server error (${resp.status})`)
    return resp.json() as Promise<{
      answer: string
      drafts: DraftExpense[]
      pending_id?: string | null
      confirmation_stage?: string | null
      saved_pending_id?: string | null
      discarded_pending_id?: string | null
      affordability?: { verdict: string; explanation: string }
      audio_wav_base64?: string | null
    }>
  },
  confirmDrafts: async (
    drafts: DraftExpense[],
    opts?: { session_id?: string; pending_id?: string }
  ) => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/drafts/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        drafts,
        session_id: opts?.session_id,
        pending_id: opts?.pending_id,
      }),
    })
    if (!resp.ok) throw new Error(`Confirm failed (${resp.status})`)
    return resp.json() as Promise<{
      saved_count: number
      errors: Array<{ error: string }>
    }>
  },
  extractReceipt: async (file: File) => {
    const form = new FormData()
    form.append("file", file)
    const resp = await fetch(`${VOICE_SERVER_URL}/api/extract/receipt`, {
      method: "POST",
      body: form,
    })
    if (!resp.ok) throw new Error(`Receipt scan failed (${resp.status})`)
    return resp.json() as Promise<{
      drafts: DraftExpense[]
      raw_text: string
      flagged_unclear: string[]
      extractor: string
    }>
  },
  tts: async (text: string, language?: string): Promise<Blob> => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/tts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language }),
    })
    if (!resp.ok) throw new Error(`TTS failed (${resp.status})`)
    return resp.blob()
  },
}

export type NewspaperHeadline = {
  id: string
  title: string
  summary: string
  page: number
  section: string
}

export type NewspaperPageMeta = {
  page: number
  char_count: number
  preview: string
}

export type NewspaperOverview = {
  doc_id: string
  title: string
  edition: string
  filename: string
  page_count: number
  headlines: NewspaperHeadline[]
  pages: NewspaperPageMeta[]
}

export const suchiApi = {
  getNewspaper: async (): Promise<NewspaperOverview> => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/suchi/newspaper`, {
      cache: "no-store",
    })
    if (!resp.ok) throw new Error(`Newspaper load failed (${resp.status})`)
    return resp.json()
  },
  getPageImageUrl: (page: number, docId: string): string =>
    `${VOICE_SERVER_URL}/api/suchi/pages/${page}/image?v=${encodeURIComponent(docId)}`,
  getPdfUrl: (docId: string): string =>
    `${VOICE_SERVER_URL}/api/suchi/pdf?v=${encodeURIComponent(docId)}`,
  getPageText: async (page: number) => {
    const resp = await fetch(
      `${VOICE_SERVER_URL}/api/suchi/pages/${page}/text`,
      { cache: "no-store" }
    )
    if (!resp.ok) throw new Error(`Page text failed (${resp.status})`)
    return resp.json() as Promise<{
      page: number
      text: string
      char_count: number
      preview: string
    }>
  },
  uploadPdf: async (file: File): Promise<NewspaperOverview> => {
    const form = new FormData()
    form.append("file", file)
    const resp = await fetch(`${VOICE_SERVER_URL}/api/suchi/upload`, {
      method: "POST",
      body: form,
    })
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}))
      throw new Error(err?.detail || `Upload failed (${resp.status})`)
    }
    return resp.json()
  },
  resetSample: async (): Promise<NewspaperOverview> => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/suchi/reset`, {
      method: "POST",
    })
    if (!resp.ok) throw new Error(`Reset failed (${resp.status})`)
    return resp.json()
  },
  chat: async (
    message: string,
    opts?: {
      language?: string
      includeAudio?: boolean
      sessionId?: string
      activePage?: number
    }
  ) => {
    const resp = await fetch(`${VOICE_SERVER_URL}/api/suchi/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        language: opts?.language,
        include_audio: opts?.includeAudio ?? false,
        session_id: opts?.sessionId ?? "suchi-default",
        active_page: opts?.activePage,
      }),
    })
    if (!resp.ok) throw new Error(`Suchi server error (${resp.status})`)
    return resp.json() as Promise<{
      answer: string
      navigate_page?: number | null
      doc_id: string
      headlines: NewspaperHeadline[]
      audio_wav_base64?: string | null
    }>
  },
}
