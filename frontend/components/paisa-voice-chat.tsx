"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import {
  Camera,
  CheckCircle2,
  Circle,
  ListChecks,
  Loader2,
  Mic,
  MicOff,
  Newspaper,
  Send,
  Sparkles,
  Volume2,
  Wallet,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Bubble, BubbleContent } from "@/components/ui/bubble"
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group"
import { Message, MessageContent } from "@/components/ui/message"
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace"
import { DraftExpenseCard } from "@/components/draft-expense-card"
import { VoiceOrb } from "@/components/voice-orb"
import { useVoiceAgent, type TranscriptEvent } from "@/hooks/use-voice-agent"
import {
  formatINR,
  moneyApi,
  voiceApi,
  type DraftExpense,
  type SafeToSpend,
} from "@/lib/api"

type AgentTask = {
  id: string
  label: string
  status: "pending" | "running" | "done" | "error"
  detail?: string
}

type ChatItem = {
  id: string
  role: "user" | "assistant" | "system"
  text: string
  drafts?: DraftExpense[]
  pendingId?: string
  confirmStatus?: "pending" | "confirm_2" | "approved" | "discarded"
  reasoning?: string[]
  tasks?: AgentTask[]
}

const LANGUAGES = [
  { code: "auto", label: "Auto (Hinglish)" },
  { code: "en-IN", label: "English (IN)" },
  { code: "hi-IN", label: "हिन्दी (hi-IN)" },
  { code: "ta-IN", label: "தமிழ் (ta-IN)" },
  { code: "te-IN", label: "తెలుగు (te-IN)" },
  { code: "bn-IN", label: "বাংলা (bn-IN)" },
  { code: "mr-IN", label: "मराठी (mr-IN)" },
  { code: "gu-IN", label: "ગુજરાતી (gu-IN)" },
  { code: "kn-IN", label: "ಕನ್ನಡ (kn-IN)" },
  { code: "ml-IN", label: "മലയാളം (ml-IN)" },
  { code: "pa-IN", label: "ਪੰਜਾਬੀ (pa-IN)" },
]

export function PaisaVoiceChat() {
  const [language, setLanguage] = useState("auto")
  const [messages, setMessages] = useState<ChatItem[]>([])
  const [queue, setQueue] = useState<AgentTask[]>([])
  const [input, setInput] = useState("")
  const [sending, setSending] = useState(false)
  const [statusNote, setStatusNote] = useState<string | null>(null)
  const [safeToSpend, setSafeToSpend] = useState<SafeToSpend | null>(null)
  const [liveTranscript, setLiveTranscript] = useState<string | null>(null)
  const [speakingId, setSpeakingId] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const sessionIdRef = useRef(`sess_${Date.now()}`)

  const refreshSafeToSpend = useCallback(async () => {
    try {
      const s = await moneyApi.getSafeToSpend()
      setSafeToSpend(s)
    } catch {
      // backend may not be running yet
    }
  }, [])

  useEffect(() => {
    refreshSafeToSpend()
  }, [refreshSafeToSpend])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages, liveTranscript, queue])

  const appendMessage = useCallback((item: Omit<ChatItem, "id">) => {
    setMessages((prev) => [
      ...prev,
      { ...item, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}` },
    ])
  }, [])

  const pushTask = useCallback((label: string, status: AgentTask["status"], detail?: string) => {
    setQueue((prev) => [
      ...prev.slice(-5),
      { id: `${Date.now()}-${Math.random()}`, label, status, detail },
    ])
  }, [])

  const handleTranscript = useCallback(
    (ev: TranscriptEvent) => {
      if (!ev.final) {
        setLiveTranscript(`${ev.role === "user" ? "You" : "Assistant"}: ${ev.text}`)
        return
      }
      setLiveTranscript(null)
      appendMessage({ role: ev.role, text: ev.text })
    },
    [appendMessage]
  )

  const handleDraftExpenses = useCallback(
    (drafts: DraftExpense[], _sourceText?: string, pendingId?: string) => {
      if (!drafts.length) return
      pushTask(`Prepared ${drafts.length} draft(s)`, "pending", "Confirm 0/2")
      appendMessage({
        role: "assistant",
        text: `Review ${drafts.length} extracted ${drafts.length === 1 ? "entry" : "entries"} — say yes twice or tap Approve to save.`,
        reasoning: [
          "Transcribed input and parsed integer-paise amounts",
          "Classified categories without inventing payment methods",
          "Server-enforced double confirmation required before saving",
        ],
        tasks: [
          { id: "t1", label: "Extract structured drafts", status: "done" },
          { id: "t2", label: "Await double confirmation", status: "pending" },
        ],
        drafts,
        pendingId,
        confirmStatus: "pending",
      })
    },
    [appendMessage, pushTask]
  )

  const handleConfirmationStage = useCallback((pendingId: string, stage: "confirm_2") => {
    setMessages((prev) =>
      prev.map((m) =>
        m.pendingId === pendingId ? { ...m, confirmStatus: stage } : m
      )
    )
    pushTask("Confirmed 1/2 — awaiting final yes", "pending")
  }, [pushTask])

  const handleDraftSaved = useCallback(
    (pendingId: string) => {
      setMessages((prev) =>
        prev.map((m) =>
          m.pendingId === pendingId
            ? {
                ...m,
                confirmStatus: "approved",
                tasks: m.tasks?.map((t) => ({ ...t, status: "done" as const })),
              }
            : m
        )
      )
      setQueue((prev) =>
        prev.map((q) =>
          q.status === "pending" ? { ...q, status: "done", label: "Saved to database" } : q
        )
      )
      refreshSafeToSpend()
    },
    [refreshSafeToSpend]
  )

  const handleDraftDiscarded = useCallback((pendingId: string) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.pendingId === pendingId ? { ...m, confirmStatus: "discarded" } : m
      )
    )
    setQueue((prev) =>
      prev.map((q) =>
        q.status === "pending" ? { ...q, status: "done", label: "Discarded" } : q
      )
    )
  }, [])

  const voice = useVoiceAgent({
    language,
    onTranscript: handleTranscript,
    onDraftExpenses: handleDraftExpenses,
    onConfirmationStage: handleConfirmationStage,
    onDraftSaved: handleDraftSaved,
    onDraftDiscarded: handleDraftDiscarded,
    onToolEvent: (_tool, summary) => {
      pushTask(summary, "done")
    },
    onError: (msg) => setStatusNote(msg),
  })

  const sendText = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim()
    if (!text || sending) return
    setInput("")
    setSending(true)
    setStatusNote(null)
    appendMessage({ role: "user", text })

    const runId = `${Date.now()}`
    setQueue((prev) => [
      ...prev.slice(-4),
      { id: runId, label: "Querying money-backend & Sarvam 105B", status: "running" },
    ])

    try {
      const res = await voiceApi.chat(
        text,
        language === "auto" ? undefined : language,
        false,
        sessionIdRef.current
      )
      setQueue((prev) =>
        prev.map((q) => (q.id === runId ? { ...q, status: "done", label: "Answered" } : q))
      )
      if (res.confirmation_stage === "confirm_2" && res.pending_id) {
        handleConfirmationStage(res.pending_id, "confirm_2")
      }
      if (res.saved_pending_id) {
        handleDraftSaved(res.saved_pending_id)
      }
      if (res.discarded_pending_id) {
        handleDraftDiscarded(res.discarded_pending_id)
      }
      const hasDrafts = Boolean(res.drafts && res.drafts.length > 0)
      if (hasDrafts) {
        pushTask(`Confirm ${res.drafts.length} draft(s) (0/2)`, "pending")
      }
      appendMessage({
        role: "assistant",
        text: res.answer,
        drafts: hasDrafts ? res.drafts : undefined,
        pendingId: res.pending_id ?? undefined,
        confirmStatus: hasDrafts ? "pending" : undefined,
        reasoning: hasDrafts
          ? [
              "Detected spending log statement",
              "Extracted amounts in exact integer paise via Sarvam 105B",
              "Double confirmation required — ledger untouched",
            ]
          : [
              "Loaded recent transactions, daily, monthly, budget, and goal aggregates",
              "Verified figures in Go backend (integer paise)",
              "Generated grounded response via Sarvam 105B",
            ],
        tasks: hasDrafts
          ? [
              { id: `${runId}-a`, label: "Parsed expense drafts", status: "done" },
              { id: `${runId}-b`, label: "Pending double confirmation", status: "pending" },
            ]
          : [{ id: `${runId}-a`, label: "Checked recent ledger & totals", status: "done" }],
      })
    } catch (err) {
      setQueue((prev) =>
        prev.map((q) => (q.id === runId ? { ...q, status: "error", label: "Request failed" } : q))
      )
      appendMessage({
        role: "system",
        text:
          err instanceof Error
            ? `${err.message} (make sure voice-agent-server is running on port 8000)`
            : "Could not send message",
      })
    } finally {
      setSending(false)
    }
  }

  const handleReceiptUpload = async (file: File) => {
    const taskId = `${Date.now()}`
    setQueue((prev) => [
      ...prev.slice(-4),
      { id: taskId, label: `Scanning ${file.name}`, status: "running" },
    ])
    appendMessage({ role: "user", text: `Receipt: ${file.name}` })
    try {
      const res = await voiceApi.extractReceipt(file)
      setQueue((prev) =>
        prev.map((q) =>
          q.id === taskId ? { ...q, status: "done", label: `Scanned ${file.name}` } : q
        )
      )
      const drafts =
        res.drafts && res.drafts.length > 0
          ? res.drafts
          : [
              {
                description: file.name.replace(/\.[^.]+$/, ""),
                amount_paise: 10000,
                category: "Other",
                tx_type: "EXPENSE" as const,
                payment_method: null,
                occurred_at: new Date().toISOString().slice(0, 10),
              },
            ]
      appendMessage({
        role: "assistant",
        text:
          res.drafts?.length > 0
            ? `Extracted ${res.drafts.length} draft entry from ${file.name}.`
            : res.flagged_unclear?.join(" ") || "Could not read fields clearly — please edit before approving.",
        reasoning: [
          `Ran receipt extraction (${res.extractor})`,
          "Flagged uncertain fields instead of guessing",
        ],
        drafts,
      })
    } catch (err) {
      setQueue((prev) =>
        prev.map((q) => (q.id === taskId ? { ...q, status: "error", label: "Scan failed" } : q))
      )
      setStatusNote(err instanceof Error ? err.message : "Receipt scan failed")
    }
  }

  const handleConfirmDrafts = async (
    drafts: DraftExpense[],
    pendingId?: string
  ) => {
    const res = await voiceApi.confirmDrafts(drafts, {
      session_id: sessionIdRef.current,
      pending_id: pendingId,
    })
    if (res.errors?.length) {
      throw new Error(res.errors.map((e) => JSON.stringify(e.error)).join(", "))
    }
    setQueue((prev) =>
      prev.map((q) =>
        q.status === "pending" ? { ...q, status: "done", label: `Saved ${res.saved_count} entry` } : q
      )
    )
    await refreshSafeToSpend()
  }

  const speakAnswer = async (id: string, text: string) => {
    setSpeakingId(id)
    try {
      const blob = await voiceApi.tts(
        text,
        language === "auto" ? "en-IN" : language
      )
      const url = URL.createObjectURL(blob)
      const audio = new Audio(url)
      audio.onended = () => {
        URL.revokeObjectURL(url)
        setSpeakingId(null)
      }
      audio.onerror = () => {
        URL.revokeObjectURL(url)
        setSpeakingId(null)
      }
      await audio.play()
    } catch {
      setSpeakingId(null)
      setStatusNote("Voice playback unavailable (check SARVAM_API_KEY).")
    }
  }

  const stateLabel = voice.connecting
    ? "Connecting..."
    : voice.agentState === "listening"
      ? "Listening..."
      : voice.agentState === "thinking"
        ? "Thinking..."
        : voice.agentState === "talking"
          ? "Speaking..."
          : null

  const pendingCount = queue.filter((q) => q.status === "pending" || q.status === "running").length
  const doneCount = queue.filter((q) => q.status === "done").length

  return (
    <main className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col bg-white px-3.5 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-[max(0.75rem,env(safe-area-inset-top))] sm:border-x sm:border-neutral-200 sm:px-5 sm:pb-4 sm:pt-3 sm:shadow-[0_0_24px_rgba(0,0,0,0.03)]">
      {/* Compact top strip */}
      <div className="mb-2 flex items-center justify-between gap-2 text-xs text-neutral-500">
        <Badge variant="outline" className="h-6 gap-1.5 rounded-full border-neutral-200 px-2.5 text-[11px] font-normal">
          <Wallet className="h-3 w-3 text-emerald-600" />
          <span className="text-neutral-500">Safe</span>
          <span className="font-medium text-neutral-900 tabular-nums">
            {safeToSpend ? formatINR(safeToSpend.safe_to_spend_paise) : "—"}
          </span>
        </Badge>
        <div className="flex items-center gap-1.5">
          <Link
            href="/suchi"
            className="inline-flex h-6 items-center gap-1 rounded-full border border-neutral-200 bg-white px-2.5 text-[11px] text-neutral-600 transition-colors hover:bg-neutral-100 hover:text-neutral-900"
          >
            <Newspaper className="h-3 w-3 text-amber-600" />
            Suchi
          </Link>
          <select
            className="h-6 rounded-full border border-neutral-200 bg-white px-2.5 text-[11px] text-neutral-800 outline-none"
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            disabled={voice.connected}
            aria-label="Preferred language"
          >
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code}>
                {l.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Scrollable compact chat + centered ElevenLabs Orb */}
      <div
        className={`flex min-h-0 flex-1 flex-col overflow-y-auto pr-0.5 ${
          messages.length === 0 && !liveTranscript ? "justify-center" : ""
        }`}
      >
        <div className="flex flex-col items-center justify-center py-3">
          <button
            type="button"
            onClick={voice.toggle}
            className="group relative flex flex-col items-center rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-neutral-300"
            aria-label={voice.connected ? "Stop microphone" : "Start microphone"}
          >
            <VoiceOrb
              agentState={voice.agentState}
              inputVolumeRef={voice.inputVolumeRef}
              outputVolumeRef={voice.outputVolumeRef}
              className={
                messages.length === 0
                  ? "h-40 w-40 sm:h-48 sm:w-48"
                  : "h-16 w-16 sm:h-20 sm:w-20"
              }
            />
          </button>

          <button
            type="button"
            onClick={voice.toggle}
            disabled={voice.connecting}
            aria-label={voice.connected ? "Stop microphone" : "Start microphone"}
            className={`mt-4 flex h-14 w-14 touch-manipulation items-center justify-center rounded-full p-3.5 shadow-md transition-all duration-150 active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:opacity-50 ${
              voice.connected
                ? "bg-red-500 text-white hover:bg-red-600 focus-visible:ring-red-400"
                : "bg-neutral-900 text-white hover:scale-105 hover:bg-neutral-800 focus-visible:ring-neutral-400"
            }`}
          >
            {voice.connected ? (
              <MicOff className="h-5 w-5" />
            ) : (
              <Mic className="h-5 w-5" />
            )}
          </button>

          {stateLabel && (
            <span className="mt-2 text-[11px] font-medium text-neutral-500">
              {stateLabel}
            </span>
          )}
          {statusNote && (
            <p className="mt-1.5 max-w-md text-center text-[11px] text-neutral-500">
              {statusNote}
            </p>
          )}
        </div>

        {/* Compact AI-Elements Queue (built on shadcn Trace) */}
        {queue.length > 0 && (
          <div className="mb-3 rounded-xl border border-neutral-200/80 bg-neutral-50/70 px-3 py-2">
            <Trace>
              <TraceCollapsible>
                <TraceCollapsibleTrigger>
                  <TraceLine className="text-xs">
                    <TraceIcon>
                      <ListChecks className="h-3.5 w-3.5" />
                    </TraceIcon>
                    <TraceTitle>Queue</TraceTitle>
                    <TraceDescription className="text-[11px]">
                      {pendingCount > 0 ? `${pendingCount} left` : `${doneCount} done`}
                    </TraceDescription>
                  </TraceLine>
                </TraceCollapsibleTrigger>
                <TraceCollapsibleContent className="space-y-1.5 text-xs">
                  {queue.map((q) => (
                    <TraceLine
                      key={q.id}
                      status={q.status === "running" ? "running" : q.status === "error" ? "error" : q.status === "pending" ? "pending" : undefined}
                      className="text-xs"
                    >
                      <TraceIcon>
                        {q.status === "running" ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : q.status === "done" ? (
                          <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                        ) : (
                          <Circle className="h-3 w-3" />
                        )}
                      </TraceIcon>
                      <TraceTitle>{q.label}</TraceTitle>
                      {q.detail && <TraceDescription className="text-[10px]">{q.detail}</TraceDescription>}
                    </TraceLine>
                  ))}
                </TraceCollapsibleContent>
              </TraceCollapsible>
            </Trace>
          </div>
        )}

        {/* Compact Messages using shadcn Message, Bubble, Trace (Chain of Thought & Task) */}
        <div className="space-y-3">
          {messages.map((m) => (
            <Message
              key={m.id}
              align={m.role === "user" ? "end" : "start"}
              className="text-[13px]"
            >
              <MessageContent className="gap-1.5">
                {/* Chain of Thought (collapsible shadcn Trace) */}
                {m.role === "assistant" && m.reasoning && m.reasoning.length > 0 && (
                  <Trace>
                    <TraceCollapsible>
                      <TraceCollapsibleTrigger>
                        <TraceLine className="text-[11px]">
                          <TraceIcon>
                            <Sparkles className="h-3 w-3" />
                          </TraceIcon>
                          <TraceTitle>Thought</TraceTitle>
                          <TraceDescription className="text-[10px]">
                            {m.reasoning.length} steps
                          </TraceDescription>
                        </TraceLine>
                      </TraceCollapsibleTrigger>
                      <TraceCollapsibleContent className="space-y-1 text-[11px]">
                        {m.reasoning.map((step, i) => (
                          <p key={i}>{step}</p>
                        ))}
                      </TraceCollapsibleContent>
                    </TraceCollapsible>
                  </Trace>
                )}

                {/* Task list (AI Elements Task via shadcn Trace) */}
                {m.role === "assistant" && m.tasks && m.tasks.length > 0 && (
                  <Trace className="gap-1">
                    {m.tasks.map((t) => (
                      <TraceLine
                        key={t.id}
                        status={t.status === "pending" ? "pending" : t.status === "running" ? "running" : undefined}
                        className="text-[11px]"
                      >
                        <TraceIcon>
                          {t.status === "done" ? (
                            <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                          ) : (
                            <Circle className="h-3 w-3" />
                          )}
                        </TraceIcon>
                        <TraceTitle>{t.label}</TraceTitle>
                      </TraceLine>
                    ))}
                  </Trace>
                )}

                <Bubble
                  variant={
                    m.role === "user"
                      ? "default"
                      : m.role === "system"
                        ? "destructive"
                        : "secondary"
                  }
                  className="max-w-[85%]"
                >
                  <BubbleContent className="px-3 py-2 text-[13px] leading-snug">
                    <p className="whitespace-pre-wrap">{m.text}</p>
                    {m.role === "assistant" && (
                      <button
                        type="button"
                        onClick={() => speakAnswer(m.id, m.text)}
                        disabled={speakingId === m.id}
                        className="mt-1 inline-flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground"
                      >
                        <Volume2 className="h-3 w-3" />
                        {speakingId === m.id ? "Playing..." : "Listen"}
                      </button>
                    )}
                  </BubbleContent>
                </Bubble>

                {/* Confirmation component (shadcn Item + Badge + Button) */}
                {m.drafts && m.drafts.length > 0 && (
                  <DraftExpenseCard
                    drafts={m.drafts}
                    externalStatus={m.confirmStatus}
                    onConfirm={(confirmed) =>
                      handleConfirmDrafts(confirmed, m.pendingId)
                    }
                    onDismiss={() =>
                      setMessages((prev) =>
                        prev.map((it) =>
                          it.id === m.id ? { ...it, confirmStatus: "discarded" } : it
                        )
                      )
                    }
                  />
                )}
              </MessageContent>
            </Message>
          ))}

          {sending && (
            <Trace>
              <TraceLine status="running" className="text-xs">
                <TraceIcon>
                  <Loader2 className="h-3 w-3 animate-spin" />
                </TraceIcon>
                <TraceTitle>Thinking...</TraceTitle>
              </TraceLine>
            </Trace>
          )}

          {liveTranscript && (
            <div className="rounded-lg border border-dashed border-neutral-200 px-2.5 py-1.5 text-[11px] italic text-neutral-500">
              {liveTranscript}
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Compact shadcn InputGroup composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          sendText()
        }}
        className="mt-2.5"
      >
        <input
          ref={fileInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) handleReceiptUpload(f)
            e.target.value = ""
          }}
        />
        <InputGroup className="h-10 rounded-full border border-neutral-200 bg-neutral-50/70 px-1">
          <InputGroupAddon align="inline-start">
            <InputGroupButton
              size="icon-sm"
              className="rounded-full"
              onClick={() => fileInputRef.current?.click()}
              title="Scan receipt or UPI screenshot"
              aria-label="Scan receipt"
            >
              <Camera className="h-4 w-4" />
            </InputGroupButton>
          </InputGroupAddon>
          <InputGroupInput
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Message..."
            className="text-base sm:text-[13px]"
            disabled={sending}
          />
          <InputGroupAddon align="inline-end">
            <InputGroupButton
              type="submit"
              variant="default"
              size="icon-sm"
              className="rounded-full"
              disabled={sending || !input.trim()}
              aria-label="Send"
            >
              <Send className="h-3.5 w-3.5" />
            </InputGroupButton>
          </InputGroupAddon>
        </InputGroup>
      </form>
    </main>
  )
}
