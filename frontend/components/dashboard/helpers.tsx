import {
  Car,
  Coffee,
  HeartPulse,
  ShoppingBag,
  ShoppingCart,
  Tv,
  Utensils,
  Wallet,
  Zap,
} from "lucide-react"

export function CategoryIcon({
  name,
  txType,
}: {
  name?: string
  txType?: string
}) {
  const low = (name || "").toLowerCase()
  const cls = "h-[18px] w-[18px] text-[#1A1A14]"
  if (txType === "INCOME") return <Wallet className={cls} strokeWidth={1.75} />
  if (low.includes("snack") || low.includes("coffee") || low.includes("tea"))
    return <Coffee className={cls} strokeWidth={1.75} />
  if (low.includes("grocer"))
    return <ShoppingCart className={cls} strokeWidth={1.75} />
  if (low.includes("transport") || low.includes("metro") || low.includes("cab"))
    return <Car className={cls} strokeWidth={1.75} />
  if (low.includes("entertain") || low.includes("subscrip"))
    return <Tv className={cls} strokeWidth={1.75} />
  if (low.includes("shop"))
    return <ShoppingBag className={cls} strokeWidth={1.75} />
  if (low.includes("health"))
    return <HeartPulse className={cls} strokeWidth={1.75} />
  if (low.includes("utilit")) return <Zap className={cls} strokeWidth={1.75} />
  if (low.includes("food") || low.includes("lunch") || low.includes("delivery"))
    return <Utensils className={cls} strokeWidth={1.75} />
  return <Wallet className={cls} strokeWidth={1.75} />
}

export function formatRelativeDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  const now = new Date()
  const startToday = new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate()
  ).getTime()
  const startDate = new Date(
    d.getFullYear(),
    d.getMonth(),
    d.getDate()
  ).getTime()
  const diffDays = Math.round((startToday - startDate) / 86400000)
  if (diffDays === 0) {
    return `Today, ${d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}`
  }
  if (diffDays === 1) return "Yesterday"
  return d.toLocaleDateString("en-IN", { month: "short", day: "numeric" })
}
