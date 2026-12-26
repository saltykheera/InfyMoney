import Link from "next/link"
import { LayoutDashboard, Mic } from "lucide-react"

export function SiteHeader() {
  return (
    <header className="flex items-center justify-between gap-4 border-b border-border/60 px-5 py-3">
      <Link href="/" className="flex items-center gap-2 text-sm font-semibold">
        <span className="inline-block h-2.5 w-2.5 rounded-full bg-emerald-500" />
        InfyMoney
      </Link>
      <nav className="flex items-center gap-1">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <Mic className="h-3.5 w-3.5" />
          Voice &amp; Chat
        </Link>
        <Link
          href="/dashboard"
          className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <LayoutDashboard className="h-3.5 w-3.5" />
          Dashboard
        </Link>
      </nav>
    </header>
  )
}
