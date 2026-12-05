import { createContext, useContext } from 'react'
import type { ApiError } from '@/lib/api'
import type { DocumentInfo } from '@/lib/types'
import type { PendingUpload } from './documents'

export type DocumentsState = {
  documents: DocumentInfo[] | null
  uploads: PendingUpload[]
  loadError: ApiError | null
  reload(): void
  upload(files: File[]): Promise<void>
  remove(name: string): Promise<boolean>
}

export const DocumentsContext = createContext<DocumentsState | null>(null)

export function useDocuments(): DocumentsState {
  const ctx = useContext(DocumentsContext)
  if (!ctx) throw new Error('useDocuments must be used inside DocumentsProvider')
  return ctx
}

export function useOptionalDocuments(): DocumentsState | null {
  return useContext(DocumentsContext)
}
