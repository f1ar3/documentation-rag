export type ThreadInfo = { id: string; title: string; updatedAt: number }

const KEY = 'rag.threads'
const TITLE_MAX = 40
const LIMIT = 50

export function threadTitle(text: string): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  return clean.length > TITLE_MAX ? `${clean.slice(0, TITLE_MAX).trimEnd()}…` : clean
}

function isThread(value: unknown): value is ThreadInfo {
  const candidate = value as ThreadInfo
  return (
    typeof candidate === 'object' &&
    candidate !== null &&
    typeof candidate.id === 'string' &&
    typeof candidate.title === 'string' &&
    typeof candidate.updatedAt === 'number'
  )
}

export function loadThreads(): ThreadInfo[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    if (!Array.isArray(parsed)) return []
    return parsed.filter(isThread).sort((left, right) => right.updatedAt - left.updatedAt)
  } catch {
    return []
  }
}

function save(threads: ThreadInfo[]): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(threads.slice(0, LIMIT)))
  } catch {
    // storage unavailable or full: the list simply is not persisted
  }
}

export function touchThread(id: string, firstMessage: string, now = Date.now()): ThreadInfo[] {
  const threads = loadThreads()
  const existing = threads.find((thread) => thread.id === id)
  const updated: ThreadInfo = existing
    ? { ...existing, updatedAt: now }
    : { id, title: threadTitle(firstMessage) || 'Новый чат', updatedAt: now }
  const next = [updated, ...threads.filter((thread) => thread.id !== id)]
  save(next)
  return next
}

export function removeThread(id: string): ThreadInfo[] {
  const next = loadThreads().filter((thread) => thread.id !== id)
  save(next)
  return next
}
