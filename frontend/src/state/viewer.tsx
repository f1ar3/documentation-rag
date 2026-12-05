import { useCallback, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { DocumentViewer } from '@/components/DocumentViewer'
import { getDocumentContent } from '@/lib/api'
import type { DocumentContent, Source } from '@/lib/types'
import { ViewerContext } from './viewer-context'
import type { ViewerState } from './viewer-context'

export type ViewerRequest = {
  name: string
  target: Source | null
  refs: Source[]
  openId: number
  focusId: number
}

export type OpenDocumentOptions = { target?: Source | null; refs?: Source[] }

export function ViewerProvider({
  children,
  load = getDocumentContent,
  initial,
}: {
  children: ReactNode
  load?: (name: string) => Promise<DocumentContent>
  initial?: { name: string } & OpenDocumentOptions
}) {
  const seq = useRef(1)
  const [request, setRequest] = useState<ViewerRequest | null>(() =>
    initial
      ? { name: initial.name, target: initial.target ?? null, refs: initial.refs ?? [], openId: 1, focusId: 1 }
      : null,
  )

  const open = useCallback((name: string, options?: OpenDocumentOptions) => {
    const id = ++seq.current
    setRequest({
      name,
      target: options?.target ?? null,
      refs: options?.refs ?? [],
      openId: id,
      focusId: id,
    })
  }, [])

  const select = useCallback((target: Source) => {
    const id = ++seq.current
    setRequest((prev) => (prev ? { ...prev, target, focusId: id } : prev))
  }, [])

  const close = useCallback(() => setRequest(null), [])

  const value = useMemo<ViewerState>(() => ({ open }), [open])
  return (
    <ViewerContext.Provider value={value}>
      {children}
      <DocumentViewer request={request} load={load} onSelect={select} onClose={close} />
    </ViewerContext.Provider>
  )
}
