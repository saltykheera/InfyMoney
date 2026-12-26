"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import {
  CheckCircle2,
  ListChecks,
  Loader2,
  Mic,
  MicOff,
  Newspaper,
  PanelLeftClose,
  PanelLeftOpen,
  Send,
  Sparkles,
  Volume2,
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
import { VoiceOrb } from "@/components/voice-orb"
import { NewspaperViewer } from "@/components/suchi/newspaper-viewer"
import { useVoiceAgent, type TranscriptEvent } from "@/hooks/use-voice-agent"
import {
  getSuchiWsUrl,
  suchiApi,
  voiceApi,
  type NewspaperHeadline,
  type NewspaperOverview,
} from "@/lib/api"

type AgentTask = {
  id: string
  label: string
  status: "running" | "done" | "error"
}

type SuchiMessage = {
  id: string
  role: "user" | "assistant" | "system"
  text: string
  reasoning?: string[]
  suggestedHeadlines?: NewspaperHeadline[]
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

function buildGreetingMessage(doc: NewspaperOverview): SuchiMessage {
  const top = doc.headlines.slice(0, 4)
  const listText = top.length
    ? top.map((h, i) => `${i + 1}. ${h.title} (Page ${h.page})`).join("\n")
    : "Pages 1 to " + doc.page_count + " are ready."
  return {
    id: `greeting-${doc.doc_id}`,
    role: "assistant",
    text:
      `Hi, I'm Suchi — your newspaper companion for ${doc.title} (${doc.edition}).\n\n` +
      `Here are today's top headlines:\n${listText}\n\n` +
      `What news should I start with? Tap any headline below or tell me if you want a quick description of these stories.`,
    reasoning: [
      `Loaded ${doc.page_count} newspaper page(s) (${doc.filename})`,
      `Extracted ${doc.headlines.length} key headlines with page citations`,
    ],
    suggestedHeadlines: top,
  }
}

export function SuchiWorkspace() {
  const [showNewspaper, setShowNewspaper] = useState(true)
  const [overview, setOverview] = useState<NewspaperOverview | null>(null)
  const [loadingPaper, setLoadingPaper] = useState(true)
  const [activePage, setActivePage] = useState(1)

  const [language, setLanguage] = useState("auto")
  const [messages, setMessages] = useState<SuchiMessage[]>([])
  const [queue, setQueue] = useState<AgentTask[]>([])
  const [input, setInput] = useState("")
  const [sending, setSending] = useState(false)
  const [statusNote, setStatusNote] = useState<string | null>(null)
  const [liveTranscript, setLiveTranscript] = useState<string | null>(null)
  const [speakingId, setSpeakingId] = useState<string | null>(null)

  const bottomRef = useRef<HTMLDivElement | null>(null)
  const sessionIdRef = useRef(`suchi_${Date.now()}`)

  const loadNewspaper = useCallback(async () => {
    setLoadingPaper(true)
    setStatusNote(null)
    try {
      const doc = await suchiApi.getNewspaper()
      setOverview(doc)
      setActivePage(1)
      setMessages([buildGreetingMessage(doc)])
    } catch (err) {
      setStatusNote(
        err instanceof Error
          ? `${err.message} (make sure voice-agent-server is running on port 8000)`
          : "Could not load newspaper"
      )
    } finally {
      setLoadingPaper(false)
    }
  }, [])

  useEffect(() => {
    loadNewspaper()
  }, [loadNewspaper])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages, liveTranscript, queue])

  const appendMessage = useCallback((item: Omit<SuchiMessage, "id">) => {
    setMessages((prev) => [
      ...prev,
      { ...item, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}` },
    ])
  }, [])

  const pushTask = useCallback((label: string, status: AgentTask["status"]) => {
    setQueue((prev) => [
      ...prev.slice(-5),
      { id: `${Date.now()}-${Math.random()}`, label, status },
    ])
  }, [])

  const handleTranscript = useCallback(
    (ev: TranscriptEvent) => {
      if (!ev.final) {
        setLiveTranscript(`${ev.role === "user" ? "You" : "Suchi"}: ${ev.text}`)
        return
      }
      setLiveTranscript(null)
      appendMessage({ role: ev.role, text: ev.text })
    },
    [appendMessage]
  )

  const handleNavigatePage = useCallback(
    (page: number) => {
      setActivePage(page)
      pushTask(`Turned to page ${page}`, "done")
    },
    [pushTask]
  )

  const voice = useVoiceAgent({
    language,
    wsUrlBuilder: getSuchiWsUrl,
    onTranscript: handleTranscript,
    onNavigatePage: handleNavigatePage,
    onToolEvent: (_tool, summary) => pushTask(summary, "done"),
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
      { id: runId, label: "Reading newspaper pages & Sarvam 105B", status: "running" },
    ])

    try {
      const res = await suchiApi.chat(text, {
        language: language === "auto" ? undefined : language,
        includeAudio: false,
        sessionId: sessionIdRef.current,
        activePage,
      })
      setQueue((prev) =>
        prev.map((q) =>
          q.id === runId ? { ...q, status: "done", label: "Answered from newspaper" } : q
        )
      )
      if (res.navigate_page && res.navigate_page >= 1) {
        setActivePage(res.navigate_page)
      }
      appendMessage({
        role: "assistant",
        text: res.answer,
        reasoning: [
          `Grounded in ${overview?.title || "newspaper"} (${overview?.page_count || 6} pages)`,
          res.navigate_page
            ? `Synced reader to Page ${res.navigate_page}`
            : `Referenced active context (Page ${activePage})`,
        ],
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

  const handleAskHeadline = (headline: NewspaperHeadline) => {
    setActivePage(headline.page)
    sendText(
      `Give me a clear description of the headline on Page ${headline.page}: "${headline.title}"`
    )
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

  const runningCount = queue.filter((q) => q.status === "running").length
  const doneCount = queue.filter((q) => q.status === "done").length

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden lg:flex-row">
      {/* Left hand side: Newspaper PDF Viewer (toggleable) */}
      {showNewspaper && (
        <div className="flex h-[46dvh] min-h-0 w-full flex-col lg:h-full lg:w-[56%] xl:w-[58%]">
          <NewspaperViewer
            overview={overview}
            loading={loadingPaper}
            activePage={activePage}
            onPageChange={setActivePage}
            onHide={() => setShowNewspaper(false)}
            onAskAboutHeadline={handleAskHeadline}
          />
        </div>
      )}

      {/* Right hand side (when newspaper visible) OR centered window (when newspaper hidden) */}
      <main
        className={`flex min-h-0 flex-1 flex-col bg-white px-3.5 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-[max(0.75rem,env(safe-area-inset-top))] sm:px-5 sm:pb-4 sm:pt-3 ${
          showNewspaper
            ? "w-full lg:w-[44%] xl:w-[42%]"
            : "mx-auto w-full max-w-2xl sm:border-x sm:border-neutral-200 sm:shadow-[0_0_24px_rgba(0,0,0,0.03)]"
        }`}
      >
        {/* Top bar */}
        <div className="mb-2 flex items-center justify-between gap-2 text-xs text-neutral-500">
          <div className="flex items-center gap-1.5">
            <Badge
              variant="outline"
              className="h-6 gap-1.5 rounded-full border-neutral-200 px-2.5 text-[11px] font-medium text-neutral-900"
            >
              <span className="inline-block h-2 w-2 rounded-full bg-amber-500" />
              Suchi
            </Badge>
            <button
              type="button"
              onClick={() => setShowNewspaper((v) => !v)}
              className="inline-flex h-6 items-center gap-1 rounded-full border border-neutral-200 bg-white px-2.5 text-[11px] text-neutral-700 transition-colors hover:bg-neutral-100"
              aria-label={showNewspaper ? "Hide newspaper" : "Show newspaper"}
            >
              {showNewspaper ? (
                <>
                  <PanelLeftClose className="h-3 w-3" />
                  <span className="hidden sm:inline">Hide newspaper</span>
                </>
              ) : (
                <>
                  <PanelLeftOpen className="h-3 w-3" />
                  <span>Show newspaper</span>
                </>
              )}
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <Link
              href="/"
              className="hidden rounded-full px-2 py-0.5 text-[11px] text-neutral-400 hover:bg-neutral-100 hover:text-neutral-700 sm:inline-block"
            >
              InfyMoney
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

        {/* Scrollable Orb + Chat Messages */}
        <div
          className={`flex min-h-0 flex-1 flex-col overflow-y-auto pr-0.5 ${
            messages.length === 0 && !liveTranscript ? "justify-center" : ""
          }`}
        >
          <div className="flex flex-col items-center justify-center py-2.5">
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
                  messages.length <= 1
                    ? "h-32 w-32 sm:h-36 sm:w-36"
                    : "h-16 w-16 sm:h-20 sm:w-20"
                }
              />
            </button>

            <button
              type="button"
              onClick={voice.toggle}
              disabled={voice.connecting}
              aria-label={voice.connected ? "Stop microphone" : "Start microphone"}
              className={`mt-3 flex h-12 w-12 touch-manipulation items-center justify-center rounded-full p-3 shadow-md transition-all duration-150 active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:opacity-50 ${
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
              <span className="mt-1.5 text-[11px] font-medium text-neutral-500">
                {stateLabel}
              </span>
            )}
            {statusNote && (
              <p className="mt-1 max-w-md text-center text-[11px] text-neutral-500">
                {statusNote}
              </p>
            )}
          </div>

          {/* Activity queue */}
          {queue.length > 0 && (
            <div className="mb-3 rounded-xl border border-neutral-200/80 bg-neutral-50/70 px-3 py-2">
              <Trace>
                <TraceCollapsible>
                  <TraceCollapsibleTrigger>
                    <TraceLine className="text-xs">
                      <TraceIcon>
                        <ListChecks className="h-3.5 w-3.5" />
                      </TraceIcon>
                      <TraceTitle>Activity</TraceTitle>
                      <TraceDescription className="text-[11px]">
                        {runningCount > 0 ? `${runningCount} active` : `${doneCount} done`}
                      </TraceDescription>
                    </TraceLine>
                  </TraceCollapsibleTrigger>
                  <TraceCollapsibleContent className="space-y-1.5 text-xs">
                    {queue.map((q) => (
                      <TraceLine
                        key={q.id}
                        status={
                          q.status === "running"
                            ? "running"
                            : q.status === "error"
                              ? "error"
                              : undefined
                        }
                        className="text-xs"
                      >
                        <TraceIcon>
                          {q.status === "running" ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                          )}
                        </TraceIcon>
                        <TraceTitle>{q.label}</TraceTitle>
                      </TraceLine>
                    ))}
                  </TraceCollapsibleContent>
                </TraceCollapsible>
              </Trace>
            </div>
          )}

          {/* Messages */}
          <div className="space-y-3">
            {messages.map((m) => (
              <Message
                key={m.id}
                align={m.role === "user" ? "end" : "start"}
                className="text-[13px]"
              >
                <MessageContent className="gap-1.5">
                  {m.role === "assistant" && m.reasoning && m.reasoning.length > 0 && (
                    <Trace>
                      <TraceCollapsible>
                        <TraceCollapsibleTrigger>
                          <TraceLine className="text-[11px]">
                            <TraceIcon>
                              <Sparkles className="h-3 w-3" />
                            </TraceIcon>
                            <TraceTitle>Sources</TraceTitle>
                            <TraceDescription className="text-[10px]">
                              {m.reasoning.length} notes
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

                  <Bubble
                    variant={
                      m.role === "user"
                        ? "default"
                        : m.role === "system"
                          ? "destructive"
                          : "secondary"
                    }
                    className="max-w-[88%]"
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

                  {/* Suggested headlines clickable chips */}
                  {m.suggestedHeadlines && m.suggestedHeadlines.length > 0 && (
                    <div className="mt-1 flex max-w-[92%] flex-wrap gap-1.5">
                      {m.suggestedHeadlines.map((h) => (
                        <button
                          key={h.id}
                          type="button"
                          onClick={() => handleAskHeadline(h)}
                          disabled={sending}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 bg-white px-2.5 py-1 text-left text-[11px] text-neutral-700 shadow-2xs transition-colors hover:border-neutral-300 hover:bg-neutral-50 disabled:opacity-50"
                        >
                          <Newspaper className="h-3 w-3 shrink-0 text-amber-600" />
                          <span className="line-clamp-1 max-w-[230px]">{h.title}</span>
                          <span className="shrink-0 text-[10px] text-neutral-400">
                            p.{h.page}
                          </span>
                        </button>
                      ))}
                    </div>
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
                  <TraceTitle>Reading newspaper...</TraceTitle>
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

        {/* Quick prompts + composer */}
        <div className="mt-2 space-y-1.5">
          {overview && (
            <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
              <button
                type="button"
                onClick={() =>
                  sendText("What news should I start with? Give me 4 top headlines.")
                }
                disabled={sending}
                className="shrink-0 rounded-full border border-neutral-200 bg-neutral-50 px-2.5 py-1 text-[11px] text-neutral-600 hover:bg-neutral-100"
              >
                Top headlines
              </button>
              <button
                type="button"
                onClick={() =>
                  sendText("Give me a quick Hinglish summary of the main front-page news.")
                }
                disabled={sending}
                className="shrink-0 rounded-full border border-neutral-200 bg-neutral-50 px-2.5 py-1 text-[11px] text-neutral-600 hover:bg-neutral-100"
              >
                Hinglish brief
              </button>
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault()
              sendText()
            }}
          >
            <InputGroup className="h-10 rounded-full border border-neutral-200 bg-neutral-50/70 px-1 pl-3">
              <InputGroupInput
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask Suchi about a headline, page, or news..."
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
        </div>
      </main>
    </div>
  )
}
