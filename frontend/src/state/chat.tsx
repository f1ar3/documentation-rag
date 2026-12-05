import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { toast } from 'sonner'
import { ApiError, getHistory, streamChat } from '@/lib/api'
import { getThreadId, newThreadId, setThreadId } from '@/lib/thread'
import { loadThreads, removeThread, touchThread } from '@/lib/threads'
import type { ChatMessage, Source } from '@/lib/types'
import { ChatContext } from './chat-context'
import type { ChatState } from './chat-context'

export type MessageStatus = 'pending' | 'streaming' | 'done' | 'error' | 'stopped'

export type UiMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  sources: Source[]
  status: MessageStatus
  error?: string
  fresh?: boolean
}

let idSeq = 0
const nextId = () => `m${++idSeq}`

function fromHistory(messages: ChatMessage[]): UiMessage[] {
  return messages.map((message) => ({
    id: nextId(),
    role: message.role,
    content: message.content,
    sources: message.sources ?? [],
    status: 'done',
  }))
}

const scheduleFrame: (callback: () => void) => number =
  typeof requestAnimationFrame === 'function'
    ? (callback) => requestAnimationFrame(callback)
    : (callback) => window.setTimeout(callback, 16)
const cancelFrame: (id: number) => void =
  typeof cancelAnimationFrame === 'function'
    ? (id) => cancelAnimationFrame(id)
    : (id) => window.clearTimeout(id)

export function ChatProvider({
  children,
  initialMessages,
}: {
  children: ReactNode
  initialMessages?: UiMessage[]
}) {
  const [threadId, setThreadState] = useState(getThreadId)
  const [threads, setThreads] = useState(loadThreads)
  const [messages, setMessages] = useState<UiMessage[]>(initialMessages ?? [])
  const [busy, setBusy] = useState(false)
  const [loadingHistory, setLoadingHistory] = useState(!initialMessages)
  const threadRef = useRef(threadId)
  const generationRef = useRef(0)
  const abortRef = useRef<AbortController | null>(null)

  const loadHistory = useCallback((id: string) => {
    const generation = ++generationRef.current
    const isCurrent = () => generationRef.current === generation
    setLoadingHistory(true)
    getHistory(id)
      .then((history) => {
        if (!isCurrent()) return
        setMessages(fromHistory(history))
        const firstQuestion = history.find((item) => item.role === 'user')
        if (firstQuestion && !loadThreads().some((thread) => thread.id === id)) {
          setThreads(touchThread(id, firstQuestion.content))
        }
      })
      .catch((err: unknown) => {
        if (!isCurrent()) return
        if (err instanceof ApiError && (err.status === 0 || err.status >= 500)) return
        toast.error(
          `Не удалось загрузить историю чата: ${err instanceof Error ? err.message : 'ошибка'}`,
        )
      })
      .finally(() => {
        if (isCurrent()) setLoadingHistory(false)
      })
  }, [])

  useEffect(() => {
    if (initialMessages) return
    loadHistory(threadRef.current)
  }, [initialMessages, loadHistory])

  useEffect(() => () => abortRef.current?.abort(), [])

  const switchTo = useCallback((id: string) => {
    generationRef.current += 1
    abortRef.current?.abort()
    abortRef.current = null
    threadRef.current = id
    setThreadState(id)
    setMessages([])
    setBusy(false)
  }, [])

  const send = useCallback((raw: string) => {
    const text = raw.trim()
    if (!text || abortRef.current) return
    const thread = threadRef.current
    generationRef.current += 1
    setLoadingHistory(false)
    setThreads(touchThread(thread, text))

    const assistantId = nextId()
    setMessages((list) => [
      ...list,
      { id: nextId(), role: 'user', content: text, sources: [], status: 'done', fresh: true },
      { id: assistantId, role: 'assistant', content: '', sources: [], status: 'pending', fresh: true },
    ])
    const patch = (update: (current: UiMessage) => UiMessage) =>
      setMessages((list) => list.map((current) => (current.id === assistantId ? update(current) : current)))

    const controller = new AbortController()
    abortRef.current = controller
    setBusy(true)

    let streamed = ''
    let frame = 0
    const flush = () => {
      frame = 0
      const content = streamed
      patch((current) => ({ ...current, content, status: current.status === 'pending' ? 'streaming' : current.status }))
    }
    const cancel = () => {
      if (frame) cancelFrame(frame)
      frame = 0
    }

    void streamChat(
      thread,
      text,
      {
        onToken(token) {
          streamed += token
          if (!frame) frame = scheduleFrame(flush)
        },
        onSources(sources, answer) {
          cancel()
          if (answer) streamed = answer
          const content = streamed
          patch((current) => ({ ...current, content, sources, status: 'streaming' }))
        },
        onError(message) {
          cancel()
          const content = streamed
          patch((current) => ({ ...current, content, status: 'error', error: message }))
        },
        onDone() {
          cancel()
          const content = streamed
          const aborted = controller.signal.aborted
          patch((current) =>
            current.status === 'error' ? current : { ...current, content, status: aborted ? 'stopped' : 'done' },
          )
          if (abortRef.current === controller) {
            abortRef.current = null
            setBusy(false)
          }
        },
      },
      controller.signal,
    )
  }, [])

  const stop = useCallback(() => abortRef.current?.abort(), [])

  const newChat = useCallback(() => {
    switchTo(newThreadId())
    setLoadingHistory(false)
  }, [switchTo])

  const selectThread = useCallback(
    (id: string) => {
      if (id === threadRef.current) return
      setThreadId(id)
      switchTo(id)
      loadHistory(id)
    },
    [switchTo, loadHistory],
  )

  const forgetThread = useCallback(
    (id: string) => {
      setThreads(removeThread(id))
      if (id === threadRef.current) newChat()
    },
    [newChat],
  )

  const reloadHistory = useCallback(() => {
    if (!abortRef.current) loadHistory(threadRef.current)
  }, [loadHistory])

  const value = useMemo<ChatState>(
    () => ({
      threadId,
      threads,
      messages,
      busy,
      loadingHistory,
      send,
      stop,
      newChat,
      selectThread,
      forgetThread,
      reloadHistory,
    }),
    [threadId, threads, messages, busy, loadingHistory, send, stop, newChat, selectThread, forgetThread, reloadHistory],
  )
  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>
}
