import { createContext, useContext } from 'react'
import type { OpenDocumentOptions } from './viewer'

export type ViewerState = {
  open(name: string, options?: OpenDocumentOptions): void
}

export const ViewerContext = createContext<ViewerState | null>(null)

const noViewer: ViewerState = { open: () => {} }

export function useDocumentViewer(): ViewerState {
  return useContext(ViewerContext) ?? noViewer
}
