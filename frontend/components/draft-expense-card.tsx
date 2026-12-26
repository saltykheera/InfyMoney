"use client"

import { useState } from "react"
import { Check, ReceiptText, Trash2, X } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemMedia,
  ItemTitle,
} from "@/components/ui/item"
import { formatINR, rupeesToPaise, type DraftExpense } from "@/lib/api"

const CATEGORIES = [
  "Food",
  "Snacks",
  "Food Delivery",
  "Transport",
  "Groceries",
  "Shopping",
  "Utilities",
  "Subscriptions",
  "Entertainment",
  "Health",
  "Other",
  "Salary",
  "Freelance",
  "Allowance",
]

export function DraftExpenseCard({
  drafts: initialDrafts,
  externalStatus,
  onConfirm,
  onDismiss,
}: {
  drafts: DraftExpense[]
  externalStatus?: "pending" | "confirm_2" | "approved" | "discarded"
  onConfirm: (confirmed: DraftExpense[]) => Promise<void>
  onDismiss: () => void
}) {
  const [items, setItems] = useState<DraftExpense[]>(initialDrafts)
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [localStatus, setLocalStatus] = useState<
    "pending" | "approved" | "discarded"
  >("pending")
  const [error, setError] = useState<string | null>(null)

  const status =
    localStatus !== "pending"
      ? localStatus
      : externalStatus === "approved" || externalStatus === "discarded"
        ? externalStatus
        : "pending"
  const awaitingFinalConfirm =
    status === "pending" && externalStatus === "confirm_2"

  const totalPaise = items.reduce((acc, d) => acc + (d.amount_paise || 0), 0)

  const updateItem = (idx: number, patch: Partial<DraftExpense>) => {
    setItems((prev) =>
      prev.map((it, i) => (i === idx ? { ...it, ...patch } : it))
    )
  }

  const removeItem = (idx: number) => {
    setItems((prev) => prev.filter((_, i) => i !== idx))
  }

  const handleApprove = async () => {
    if (items.length === 0) return
    setSaving(true)
    setError(null)
    try {
      await onConfirm(items)
      setLocalStatus("approved")
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save drafts")
    } finally {
      setSaving(false)
    }
  }

  if (status === "approved") {
    return (
      <Item variant="muted" size="xs" className="border border-emerald-500/20 bg-emerald-500/5">
        <ItemMedia variant="icon">
          <Check className="h-3.5 w-3.5 text-emerald-600" />
        </ItemMedia>
        <ItemContent>
          <ItemTitle className="text-xs text-emerald-700">
            Saved {items.length} {items.length === 1 ? "entry" : "entries"} ·{" "}
            <span className="tabular-nums">{formatINR(totalPaise)}</span>
          </ItemTitle>
        </ItemContent>
        <Badge variant="secondary" className="h-4 px-1.5 text-[10px]">
          Approved
        </Badge>
      </Item>
    )
  }

  if (status === "discarded") {
    return (
      <Item variant="muted" size="xs">
        <ItemMedia variant="icon">
          <X className="h-3.5 w-3.5 text-muted-foreground" />
        </ItemMedia>
        <ItemContent>
          <ItemTitle className="text-xs text-muted-foreground">
            Draft discarded
          </ItemTitle>
        </ItemContent>
      </Item>
    )
  }

  return (
    <div className="space-y-1.5">
      {/* shadcn Confirmation pattern built with Item + Badge + Button */}
      <Item variant="outline" size="sm" className="flex-col items-stretch gap-2.5 bg-white py-2.5 sm:flex-row sm:items-center">
        <div className="flex min-w-0 flex-1 items-center gap-2.5">
          <ItemMedia variant="icon" className="size-7 rounded-lg bg-neutral-100">
            <ReceiptText className="h-3.5 w-3.5 text-neutral-700" />
          </ItemMedia>
          <ItemContent className="min-w-0">
            <ItemTitle className="flex-wrap text-xs">
              Save {items.length} {items.length === 1 ? "expense" : "expenses"}
              <Badge variant="secondary" className="h-4 px-1.5 text-[10px] tabular-nums">
                {formatINR(totalPaise)}
              </Badge>
              {awaitingFinalConfirm && (
                <Badge variant="outline" className="h-4 border-amber-400 px-1.5 text-[10px] text-amber-700">
                  Confirm 2/2
                </Badge>
              )}
            </ItemTitle>
            <ItemDescription className="truncate text-[11px]">
              {awaitingFinalConfirm
                ? "Say yes again to confirm or tap Approve."
                : items
                    .map((d) => `${d.description} (${formatINR(d.amount_paise)})`)
                    .join(" · ")}
            </ItemDescription>
          </ItemContent>
        </div>
        <ItemActions className="justify-end gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={() => setEditing((v) => !v)}
          >
            {editing ? "Done" : "Edit"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 px-2.5 text-xs"
            disabled={saving}
            onClick={() => {
              setLocalStatus("discarded")
              onDismiss()
            }}
          >
            Discard
          </Button>
          <Button
            type="button"
            size="sm"
            className="h-7 px-2.5 text-xs"
            disabled={saving || items.length === 0 || totalPaise <= 0}
            onClick={handleApprove}
          >
            {saving ? "Saving..." : "Approve"}
          </Button>
        </ItemActions>
      </Item>

      {editing && (
        <div className="space-y-1.5 rounded-xl border border-neutral-200 bg-neutral-50/70 p-2">
          {items.map((d, idx) => (
            <div
              key={`${idx}-${d.description}`}
              className="grid grid-cols-6 items-center gap-1.5 sm:grid-cols-12"
            >
              <Input
                className="col-span-4 h-8 bg-white text-xs sm:col-span-4 sm:h-7"
                value={d.description}
                onChange={(e) => updateItem(idx, { description: e.target.value })}
                aria-label="Description"
              />
              <Input
                className="col-span-2 h-8 bg-white text-xs tabular-nums sm:col-span-2 sm:h-7"
                type="number"
                min="1"
                step="1"
                value={String(d.amount_paise / 100)}
                onChange={(e) =>
                  updateItem(idx, { amount_paise: rupeesToPaise(e.target.value) })
                }
                aria-label="Amount in rupees"
              />
              <select
                className="col-span-3 h-8 rounded-md border border-input bg-white px-1.5 text-xs sm:col-span-3 sm:h-7"
                value={d.category}
                onChange={(e) => updateItem(idx, { category: e.target.value })}
                aria-label="Category"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <select
                className="col-span-2 h-8 rounded-md border border-input bg-white px-1 text-xs sm:col-span-2 sm:h-7"
                value={d.payment_method ?? ""}
                onChange={(e) =>
                  updateItem(idx, {
                    payment_method: (e.target.value ||
                      null) as DraftExpense["payment_method"],
                  })
                }
                aria-label="Payment method"
              >
                <option value="">Method</option>
                <option value="UPI">UPI</option>
                <option value="CASH">Cash</option>
                <option value="BANK">Bank</option>
              </select>
              <Button
                variant="ghost"
                size="icon"
                className="col-span-1 h-8 w-8 sm:h-7 sm:w-7"
                onClick={() => removeItem(idx)}
                aria-label="Remove draft"
              >
                <Trash2 className="h-3 w-3 text-muted-foreground" />
              </Button>
            </div>
          ))}
        </div>
      )}

      {error && <p className="px-1 text-[11px] text-destructive">{error}</p>}
    </div>
  )
}
