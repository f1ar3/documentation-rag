import { useCallback, useEffect, useRef } from 'react'
import type { Source } from '@/lib/types'
import { useChat } from '@/state/chat-context'
import { useDocumentViewer } from '@/state/viewer-context'
import { Composer } from './Composer'
import { EmptyState } from './EmptyState'
import { MessageList } from './MessageList'

export function Chat() {
  const { messages, busy, loadingHistory, send } = useChat()
  const viewer = useDocumentViewer()

  const messagesRef = useRef(messages)
  useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  const openSource = useCallback(
    (messageId: string, source: Source) => {
      const message = messagesRef.current.find((item) => item.id === messageId)
      viewer.open(source.source, { target: source, refs: message?.sources ?? [source] })
    },
    [viewer],
  )

  const empty = messages.length === 0

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {empty && !loadingHistory && <EmptyState onPick={send} />}
      {empty && loadingHistory && <div className="flex-1" aria-busy="true" />}
      {!empty && <MessageList messages={messages} busy={busy} onOpenSource={openSource} />}
      <Composer />
    </div>
  )
}
