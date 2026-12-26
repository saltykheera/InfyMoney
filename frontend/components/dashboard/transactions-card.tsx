"use client"

import { useState } from "react"
import { MoreVertical, RotateCcw, Search } from "lucide-react"
import { formatINR, type Transaction } from "@/lib/api"
import { CategoryIcon, formatRelativeDate } from "./helpers"

export function TransactionsCard({
  txs,
  searchQ,
  onSearchChange,
  onReverse,
  onAddTx,
}: {
  txs: Transaction[]
  searchQ: string
  onSearchChange: (q: string) => void
  onReverse: (id: string) => void
  onAddTx: () => void
}) {
  const [openMenuId, setOpenMenuId] = useState<string | null>(null)

  return (
    <section className="rounded-[20px] border border-[#EAEAE6] bg-white p-4 shadow-[0_1px_2px_rgba(24,24,20,0.03)] sm:p-5">
      <div className="mb-3.5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-[#1A1A14]">
            Recent Transactions
          </h2>
          <p className="mt-0.5 text-[12px] text-[#7B7A69]">
            Your latest account activity.
          </p>
        </div>
        <button
          type="button"
          onClick={onAddTx}
          className="rounded-full border border-[#E5E5DF] bg-white px-3 py-1 text-[12px] font-medium text-[#1A1A14] transition-colors hover:bg-[#F6F6F4]"
        >
          Add Expense
        </button>
      </div>

      <div className="relative mb-3">
        <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-[#7B7A69]" />
        <input
          value={searchQ}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="Search merchant, category, or note..."
          className="h-8.5 w-full rounded-[10px] bg-[#F5F5F2] pl-8.5 pr-3 text-[12px] text-[#1A1A14] placeholder:text-[#9A998C] outline-none"
        />
      </div>

      <div className="divide-y divide-[#F0EFEA]">
        {txs.map((t) => {
          const isIncome = t.tx_type === "INCOME"
          return (
            <div
              key={t.id}
              className={`relative grid grid-cols-12 items-center gap-2 py-2.5 ${
                t.is_reversed || t.tx_type === "REVERSAL" ? "opacity-50" : ""
              }`}
            >
              <div className="col-span-6 flex items-center gap-2.5 sm:col-span-5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-[#F5F5F2]">
                  <CategoryIcon name={t.category_name} txType={t.tx_type} />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-[13px] font-medium text-[#1A1A14]">
                    {t.counterparty || t.note || t.tx_type}
                    {t.is_reversed && (
                      <span className="ml-1.5 text-[10px] font-normal text-[#7B7A69]">
                        (Reversed)
                      </span>
                    )}
                  </p>
                  <p className="truncate text-[11px] text-[#7B7A69]">
                    {t.category_name || t.tx_type}
                    <span className="sm:hidden">
                      {" · "}
                      {formatRelativeDate(t.occurred_at)}
                    </span>
                  </p>
                </div>
              </div>

              <p className="col-span-3 hidden text-[12px] text-[#7B7A69] sm:block">
                {formatRelativeDate(t.occurred_at)}
              </p>

              <div className="col-span-6 flex items-center justify-end gap-2 sm:col-span-4">
                <span
                  className={`text-[13px] font-semibold tabular-nums ${
                    isIncome ? "text-[#10B981]" : "text-[#1A1A14]"
                  }`}
                >
                  {isIncome ? "+" : "-"}
                  {formatINR(t.total_amount_paise)}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    setOpenMenuId(openMenuId === t.id ? null : t.id)
                  }
                  aria-label="Transaction actions"
                  className="rounded-full p-1 text-[#1A1A14] hover:bg-[#F5F5F2]"
                >
                  <MoreVertical className="h-3.5 w-3.5" />
                </button>
              </div>

              {openMenuId === t.id &&
                !t.is_reversed &&
                t.tx_type !== "REVERSAL" && (
                  <div className="absolute right-1 top-10 z-20 rounded-[12px] border border-[#E5E5DF] bg-white p-1 shadow-md sm:right-6">
                    <button
                      type="button"
                      onClick={() => {
                        setOpenMenuId(null)
                        onReverse(t.id)
                      }}
                      className="flex items-center gap-1.5 rounded-[8px] px-2.5 py-1 text-[12px] font-medium text-[#1A1A14] hover:bg-[#F6F6F4]"
                    >
                      <RotateCcw className="h-3 w-3" />
                      Reverse entry
                    </button>
                  </div>
                )}
            </div>
          )
        })}
        {txs.length === 0 && (
          <p className="py-7 text-center text-[12px] text-[#7B7A69]">
            No transactions yet.
          </p>
        )}
      </div>
    </section>
  )
}
