"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { AgentState } from "@/components/ui/orb"
import { getVoiceWsUrl, type DraftExpense } from "@/lib/api"

export type TranscriptEvent = {
  role: "user" | "assistant"
  text: string
  final: boolean
  language?: string | null
}

type UseVoiceAgentOptions = {
  language: string
  wsUrlBuilder?: (language: string) => string
  onTranscript?: (ev: TranscriptEvent) => void
  onDraftExpenses?: (
    drafts: DraftExpense[],
    sourceText?: string,
    pendingId?: string
  ) => void
  onConfirmationStage?: (pendingId: string, stage: "confirm_2") => void
  onDraftSaved?: (pendingId: string, summary?: string) => void
  onDraftDiscarded?: (pendingId: string) => void
  onNavigatePage?: (page: number) => void
  onToolEvent?: (tool: string, summary: string) => void
  onError?: (message: string) => void
}

const INPUT_SAMPLE_RATE = 16000
const OUTPUT_SAMPLE_RATE = 24000

function downsampleTo16kInt16(
  input: Float32Array,
  inputRate: number
): ArrayBuffer {
  const ratio = inputRate / INPUT_SAMPLE_RATE
  const outLen = Math.floor(input.length / ratio)
  const buf = new ArrayBuffer(outLen * 2)
  const view = new DataView(buf)
  for (let i = 0; i < outLen; i++) {
    const srcIdx = Math.min(input.length - 1, Math.floor(i * ratio))
    const sample = Math.max(-1, Math.min(1, input[srcIdx]))
    view.setInt16(i * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true)
  }
  return buf
}

function rmsVolume(samples: Float32Array): number {
  let sum = 0
  for (let i = 0; i < samples.length; i++) {
    sum += samples[i] * samples[i]
  }
  return Math.min(1, Math.sqrt(sum / Math.max(1, samples.length)) * 3.5)
}

export function useVoiceAgent({
  language,
  wsUrlBuilder = getVoiceWsUrl,
  onTranscript,
  onDraftExpenses,
  onConfirmationStage,
  onDraftSaved,
  onDraftDiscarded,
  onNavigatePage,
  onToolEvent,
  onError,
}: UseVoiceAgentOptions) {
  const [connected, setConnected] = useState(false)
  const [connecting, setConnecting] = useState(false)
  const [agentState, setAgentState] = useState<AgentState>(null)

  const inputVolumeRef = useRef(0)
  const outputVolumeRef = useRef(0)

  const wsRef = useRef<WebSocket | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const processorRef = useRef<ScriptProcessorNode | null>(null)
  const nextPlayTimeRef = useRef(0)
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set())

  const callbacksRef = useRef({
    onTranscript,
    onDraftExpenses,
    onConfirmationStage,
    onDraftSaved,
    onDraftDiscarded,
    onNavigatePage,
    onToolEvent,
    onError,
  })
  useEffect(() => {
    callbacksRef.current = {
      onTranscript,
      onDraftExpenses,
      onConfirmationStage,
      onDraftSaved,
      onDraftDiscarded,
      onNavigatePage,
      onToolEvent,
      onError,
    }
  }, [
    onTranscript,
    onDraftExpenses,
    onConfirmationStage,
    onDraftSaved,
    onDraftDiscarded,
    onNavigatePage,
    onToolEvent,
    onError,
  ])

  const stopPlayback = useCallback(() => {
    for (const src of activeSourcesRef.current) {
      try {
        src.stop()
      } catch {
        // already stopped
      }
    }
    activeSourcesRef.current.clear()
    nextPlayTimeRef.current = 0
    outputVolumeRef.current = 0
  }, [])

  const schedulePCM24k = useCallback((arrayBuf: ArrayBuffer) => {
    const ctx = audioCtxRef.current
    if (!ctx || arrayBuf.byteLength < 2) return
    const view = new DataView(arrayBuf)
    const samples = Math.floor(arrayBuf.byteLength / 2)
    const float32 = new Float32Array(samples)
    let sum = 0
    for (let i = 0; i < samples; i++) {
      const s = view.getInt16(i * 2, true) / 32768
      float32[i] = s
      sum += s * s
    }
    outputVolumeRef.current = Math.min(1, Math.sqrt(sum / Math.max(1, samples)) * 3.0)

    const buffer = ctx.createBuffer(1, samples, OUTPUT_SAMPLE_RATE)
    buffer.copyToChannel(float32, 0)

    const src = ctx.createBufferSource()
    src.buffer = buffer
    src.connect(ctx.destination)

    const now = ctx.currentTime
    const startAt = Math.max(now + 0.01, nextPlayTimeRef.current)
    src.start(startAt)
    nextPlayTimeRef.current = startAt + buffer.duration

    activeSourcesRef.current.add(src)
    src.onended = () => {
      activeSourcesRef.current.delete(src)
      if (activeSourcesRef.current.size === 0) {
        outputVolumeRef.current = 0
      }
    }
  }, [])

  const disconnect = useCallback(() => {
    stopPlayback()
    if (processorRef.current) {
      processorRef.current.disconnect()
      processorRef.current = null
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop())
      mediaStreamRef.current = null
    }
    if (wsRef.current) {
      try {
        wsRef.current.close()
      } catch {
        // ignore
      }
      wsRef.current = null
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {})
      audioCtxRef.current = null
    }
    inputVolumeRef.current = 0
    outputVolumeRef.current = 0
    setConnected(false)
    setConnecting(false)
    setAgentState(null)
  }, [stopPlayback])

  const connect = useCallback(async () => {
    if (connected || connecting) return
    setConnecting(true)
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      })
      mediaStreamRef.current = stream

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext })
          .webkitAudioContext
      const ctx = new AudioCtx()
      audioCtxRef.current = ctx
      await ctx.resume()

      const ws = new WebSocket(wsUrlBuilder(language))
      ws.binaryType = "arraybuffer"
      wsRef.current = ws

      ws.onopen = () => {
        setConnecting(false)
        setConnected(true)
        setAgentState("listening")

        // Capture mic PCM chunks (~50ms cadence for Sarvam Realtime STT)
        const source = ctx.createMediaStreamSource(stream)
        const processor = ctx.createScriptProcessor(2048, 1, 1)
        processorRef.current = processor
        processor.onaudioprocess = (ev) => {
          const ch = ev.inputBuffer.getChannelData(0)
          inputVolumeRef.current = rmsVolume(ch)
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(downsampleTo16kInt16(ch, ctx.sampleRate))
          }
        }
        source.connect(processor)
        processor.connect(ctx.destination)
      }

      ws.onmessage = (event) => {
        if (event.data instanceof ArrayBuffer) {
          schedulePCM24k(event.data)
          return
        }
        if (typeof event.data === "string") {
          try {
            const msg = JSON.parse(event.data)
            if (msg.type === "agent_state") {
              setAgentState(msg.state === "idle" ? null : msg.state)
            } else if (msg.type === "interrupted") {
              stopPlayback()
              setAgentState("listening")
            } else if (msg.type === "transcript") {
              callbacksRef.current.onTranscript?.({
                role: msg.role,
                text: msg.text,
                final: Boolean(msg.final),
                language: msg.language,
              })
            } else if (msg.type === "draft_expenses") {
              callbacksRef.current.onDraftExpenses?.(
                msg.drafts || [],
                msg.source_text,
                msg.pending_id
              )
            } else if (msg.type === "confirmation_stage") {
              callbacksRef.current.onConfirmationStage?.(
                msg.pending_id,
                msg.stage
              )
            } else if (msg.type === "draft_saved") {
              callbacksRef.current.onDraftSaved?.(msg.pending_id, msg.summary)
            } else if (msg.type === "draft_discarded") {
              callbacksRef.current.onDraftDiscarded?.(msg.pending_id)
            } else if (msg.type === "navigate_page" && typeof msg.page === "number") {
              callbacksRef.current.onNavigatePage?.(msg.page)
            } else if (msg.type === "tool_event") {
              callbacksRef.current.onToolEvent?.(msg.tool, msg.summary)
            } else if (msg.type === "error") {
              callbacksRef.current.onError?.(msg.message || "Voice agent error")
            }
          } catch {
            // ignore malformed JSON
          }
        }
      }

      ws.onerror = () => {
        callbacksRef.current.onError?.(
          "Could not reach voice-agent-server on WebSocket. Ensure FastAPI is running on port 8000."
        )
        disconnect()
      }

      ws.onclose = () => {
        disconnect()
      }
    } catch (err) {
      callbacksRef.current.onError?.(
        err instanceof Error ? err.message : "Microphone permission denied"
      )
      disconnect()
    }
  }, [connected, connecting, language, wsUrlBuilder, disconnect, schedulePCM24k, stopPlayback])

  useEffect(() => {
    return () => {
      disconnect()
    }
  }, [disconnect])

  return {
    connected,
    connecting,
    agentState,
    inputVolumeRef,
    outputVolumeRef,
    connect,
    disconnect,
    toggle: connected ? disconnect : connect,
  }
}
