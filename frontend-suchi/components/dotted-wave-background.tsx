"use client"

import { useEffect, useRef } from "react"

export function DottedWaveBackground() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext("2d")
    if (!ctx) return

    const reducedMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)"
    ).matches

    let animId = 0
    let width = 0
    let height = 0

    const SPACING = 24
    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      width = window.innerWidth
      height = window.innerHeight
      canvas.width = Math.floor(width * dpr)
      canvas.height = Math.floor(height * dpr)
      canvas.style.width = `${width}px`
      canvas.style.height = `${height}px`
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    }

    const draw = (timeMs: number) => {
      const t = timeMs * 0.0012
      ctx.clearRect(0, 0, width, height)

      const cols = Math.ceil(width / SPACING) + 1
      const rows = Math.ceil(height / SPACING) + 1

      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const baseX = c * SPACING
          const baseY = r * SPACING

          // Smooth overlapping sine waves for organic rippling motion
          const wave =
            Math.sin(c * 0.28 + t) * 0.6 +
            Math.cos(r * 0.24 - t * 0.85) * 0.4
          const offsetY = wave * 4.5
          const radius = 1.2 + (wave + 1) * 0.55
          const alpha = 0.14 + (wave + 1) * 0.11

          ctx.fillStyle = `rgba(115, 115, 115, ${alpha.toFixed(3)})`
          ctx.beginPath()
          ctx.arc(baseX, baseY + offsetY, radius, 0, Math.PI * 2)
          ctx.fill()
        }
      }

      if (!reducedMotion) {
        animId = requestAnimationFrame(draw)
      }
    }

    resize()
    draw(0)
    window.addEventListener("resize", resize)

    return () => {
      cancelAnimationFrame(animId)
      window.removeEventListener("resize", resize)
    }
  }, [])

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0"
    />
  )
}
