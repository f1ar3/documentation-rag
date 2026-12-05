import { createContext, useContext } from 'react'
import type { ThreadInfo } from '@/lib/threads'
import type { UiMessage } from './chat'

export type ChatState = {
  threadId: string
  threads: ThreadInfo[]
  messages: UiMessage[]
  busy: boolean
  loadingHistory: boolean
  send(text: string): void
  stop(): void
  newChat(): void
  selectThread(id: string): void
  forgetThread(id: string): void
  reloadHistory(): void
}

export const ChatContext = createContext<ChatState | null>(null)

export function useChat(): ChatState {
  const ctx = useContext(ChatContext)
  if (!ctx) throw new Error('useChat must be used inside ChatProvider')
  return ctx
}
