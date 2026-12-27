"use client"

import React, { Component, Suspense } from "react"
import dynamic from "next/dynamic"
import type { AgentState } from "@/components/ui/orb"

const ElevenLabsOrb = dynamic(
  () => import("@/components/ui/orb").then((m) => m.Orb),
  { ssr: false }
)

class OrbErrorBoundary extends Component<
  { children: React.ReactNode; fallback: React.ReactNode },
  { hasError: boolean }
> {
  constructor(props: { children: React.ReactNode; fallback: React.ReactNode }) {
    super(props)
    this.state = { hasError: false }
  }
  static getDerivedStateFromError() {
    return { hasError: true }
  }
  render() {
    if (this.state.hasError) return this.props.fallback
    return this.props.children
  }
}

function OrbFallback({ state }: { state: AgentState }) {
  return (
    <div
      className="flex h-full w-full items-center justify-center rounded-full border border-border bg-gradient-to-br from-emerald-400/30 via-teal-500/20 to-sky-400/30"
      aria-label={`Voice orb (${state ?? "idle"})`}
    >
      <div
        className={`h-2/3 w-2/3 rounded-full bg-gradient-to-tr from-emerald-500/40 to-cyan-400/40 ${
          state === "talking" || state === "listening" ? "animate-pulse" : ""
        }`}
      />
    </div>
  )
}

export function VoiceOrb({
  agentState,
  inputVolumeRef,
  outputVolumeRef,
  className = "h-44 w-44 sm:h-52 sm:w-52",
}: {
  agentState: AgentState
  inputVolumeRef: React.RefObject<number>
  outputVolumeRef: React.RefObject<number>
  className?: string
}) {
  return (
    <div className={className}>
      <OrbErrorBoundary fallback={<OrbFallback state={agentState} />}>
        <Suspense fallback={<OrbFallback state={agentState} />}>
          <ElevenLabsOrb
            colors={["#34D399", "#0EA5E9"]}
            agentState={agentState}
            volumeMode="auto"
            inputVolumeRef={inputVolumeRef}
            outputVolumeRef={outputVolumeRef}
            className="h-full w-full"
          />
        </Suspense>
      </OrbErrorBoundary>
    </div>
  )
}
