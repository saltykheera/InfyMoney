"use client"

import { useEffect, useRef, useState } from "react"
import {
  ChevronLeft,
  ChevronRight,
  ListTree,
  Loader2,
  Newspaper,
  X,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  suchiApi,
  type NewspaperHeadline,
  type NewspaperOverview,
} from "@/lib/api"

type NewspaperViewerProps = {
  overview: NewspaperOverview | null
  loading: boolean
  activePage: number
  onPageChange: (page: number) => void
  onHide: () => void
  onAskAboutHeadline: (headline: NewspaperHeadline) => void
}

export function NewspaperViewer({
  overview,
  loading,
  activePage,
  onPageChange,
  onHide,
  onAskAboutHeadline,
}: NewspaperViewerProps) {
  const [zoom, setZoom] = useState(100)
  const [imageError, setImageError] = useState(false)
  const [keynotesOpen, setKeynotesOpen] = useState(false)
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const keynotesRef = useRef<HTMLDivElement | null>(null)

  const pageCount = overview?.page_count ?? 0
  const docId = overview?.doc_id ?? "init"
  const pageHeadlines =
    overview?.headlines.filter((h) => h.page === activePage) ?? []
  const displayHeadlines =
    pageHeadlines.length > 0 ? pageHeadlines : (overview?.headlines ?? [])

  useEffect(() => {
    setImageError(false)
  }, [activePage, docId])

  useEffect(() => {
    if (!keynotesOpen) return
    const onPointerDown = (e: PointerEvent) => {
      if (
        keynotesRef.current &&
        !keynotesRef.current.contains(e.target as Node)
      ) {
        setKeynotesOpen(false)
      }
    }
    window.addEventListener("pointerdown", onPointerDown)
    return () => window.removeEventListener("pointerdown", onPointerDown)
  }, [keynotesOpen])

  // Trackpad pinch-to-zoom (ctrlKey on macOS/Chrome/Brave) & Ctrl/Cmd + wheel zoom
  useEffect(() => {
    const el = canvasRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const factor = e.deltaY < 0 ? 1.06 : 0.94
      setZoom((prev) =>
        Math.round(Math.max(60, Math.min(240, prev * factor)))
      )
    }
    el.addEventListener("wheel", onWheel, { passive: false })
    return () => el.removeEventListener("wheel", onWheel)
  }, [])

  return (
    <section
      aria-label="Newspaper reader"
      className="flex min-h-0 flex-1 flex-col border-b border-neutral-200 bg-neutral-50/90 lg:border-b-0 lg:border-r"
    >
      {/* Top toolbar */}
      <div className="flex items-center justify-between gap-2 border-b border-neutral-200 bg-white px-3.5 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-neutral-900 text-white">
            <Newspaper className="h-3.5 w-3.5" />
          </div>
          <div className="min-w-0">
            <h2 className="truncate text-xs font-semibold text-neutral-900">
              {overview?.title || "Newspaper"}
            </h2>
            <p className="truncate text-[11px] text-neutral-500">
              {overview?.edition || "Loading edition..."}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          {/* Icon-only keynotes / headlines button */}
          {displayHeadlines.length > 0 && (
            <div ref={keynotesRef} className="relative">
              <Button
                type="button"
                variant={keynotesOpen ? "default" : "outline"}
                size="icon"
                onClick={() => setKeynotesOpen((v) => !v)}
                aria-label="Keynotes"
                title="Page keynotes"
                className="h-7 w-7 rounded-full"
              >
                <ListTree className="h-3.5 w-3.5" />
              </Button>

              {keynotesOpen && (
                <div className="absolute right-0 top-9 z-30 w-72 rounded-xl border border-neutral-200 bg-white p-2 shadow-lg">
                  <div className="mb-1.5 px-1.5 text-[10px] font-medium uppercase tracking-wider text-neutral-400">
                    {pageHeadlines.length > 0
                      ? `Keynotes · Page ${activePage}`
                      : "Top Keynotes"}
                  </div>
                  <div className="max-h-64 space-y-1 overflow-y-auto">
                    {displayHeadlines.map((h) => (
                      <button
                        key={h.id}
                        type="button"
                        onClick={() => {
                          setKeynotesOpen(false)
                          onAskAboutHeadline(h)
                        }}
                        className="flex w-full items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-[11.5px] text-neutral-700 transition-colors hover:bg-neutral-100"
                      >
                        <span className="line-clamp-2 leading-snug">
                          {h.title}
                        </span>
                        <span className="shrink-0 text-[10px] text-neutral-400">
                          p.{h.page}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onHide}
            title="Hide newspaper and center Suchi chat"
            aria-label="Hide newspaper"
            className="h-7 gap-1 rounded-full px-2.5 text-[11px] text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
          >
            <X className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Hide</span>
          </Button>
        </div>
      </div>

      {/* Centered pagination bar */}
      <div className="flex items-center justify-center border-b border-neutral-200/80 bg-neutral-50 px-3.5 py-2">
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="outline"
            size="icon"
            onClick={() => onPageChange(Math.max(1, activePage - 1))}
            disabled={activePage <= 1 || pageCount === 0}
            className="h-7 w-7 rounded-full"
            aria-label="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </Button>
          <div className="flex items-center gap-1">
            {Array.from({ length: pageCount }, (_, i) => i + 1).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => onPageChange(p)}
                className={`h-7 min-w-7 rounded-full px-2 text-[11px] font-medium transition-colors ${
                  p === activePage
                    ? "bg-neutral-900 text-white"
                    : "border border-neutral-200 bg-white text-neutral-600 hover:bg-neutral-100"
                }`}
              >
                {p}
              </button>
            ))}
          </div>
          <Button
            type="button"
            variant="outline"
            size="icon"
            onClick={() => onPageChange(Math.min(pageCount, activePage + 1))}
            disabled={activePage >= pageCount || pageCount === 0}
            className="h-7 w-7 rounded-full"
            aria-label="Next page"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {/* Main page canvas (pinch/trackpad zoom + double-click reset) */}
      <div
        ref={canvasRef}
        onDoubleClick={() => setZoom((z) => (z === 100 ? 140 : 100))}
        className="min-h-0 flex-1 overflow-auto p-3 sm:p-4"
      >
        {loading ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-neutral-500">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading newspaper edition...
          </div>
        ) : !overview ? (
          <div className="flex h-full items-center justify-center text-center text-xs text-neutral-500">
            Could not load newspaper. Ensure voice-agent-server is running on port 8000.
          </div>
        ) : (
          <div className="flex min-h-full items-start justify-center">
            {imageError ? (
              <div className="rounded-xl border border-neutral-200 bg-white p-6 text-center text-xs text-neutral-500">
                Could not render page {activePage} image.
              </div>
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={suchiApi.getPageImageUrl(activePage, docId)}
                alt={`${overview.title} page ${activePage}`}
                onError={() => setImageError(true)}
                style={{ width: `${zoom}%` }}
                className="h-auto max-w-none rounded-lg border border-neutral-200 bg-white shadow-sm transition-[width] duration-75"
              />
            )}
          </div>
        )}
      </div>
    </section>
  )
}
