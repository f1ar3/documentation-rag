import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { toast } from 'sonner'
import { ApiError, deleteDocument, listDocuments, uploadDocuments } from '@/lib/api'
import { isAccepted } from '@/lib/files'
import type { DocumentInfo } from '@/lib/types'
import { DocumentsContext } from './documents-context'
import type { DocumentsState } from './documents-context'

const MAX_FILE_SIZE = 20 * 1024 * 1024

export type PendingUpload = { id: number; name: string }

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback
}

function merge(list: DocumentInfo[], doc: DocumentInfo): DocumentInfo[] {
  const rest = list.filter((item) => item.name !== doc.name)
  return [...rest, doc].sort((left, right) => left.name.localeCompare(right.name, 'ru'))
}

export function DocumentsProvider({
  children,
  initialDocuments,
}: {
  children: ReactNode
  initialDocuments?: DocumentInfo[]
}) {
  const [documents, setDocuments] = useState<DocumentInfo[] | null>(initialDocuments ?? null)
  const [uploads, setUploads] = useState<PendingUpload[]>([])
  const [loadError, setLoadError] = useState<ApiError | null>(null)
  const uploadSeq = useRef(0)
  const loadSeq = useRef(0)

  const reload = useCallback(() => {
    const seq = ++loadSeq.current
    listDocuments()
      .then((docs) => {
        if (seq !== loadSeq.current) return
        setDocuments(docs)
        setLoadError(null)
      })
      .catch((err: unknown) => {
        if (seq !== loadSeq.current) return
        setDocuments((prev) => prev ?? [])
        setLoadError(
          err instanceof ApiError ? err : new ApiError(0, 'Не удалось загрузить список документов'),
        )
      })
  }, [])

  useEffect(() => {
    if (initialDocuments) return
    reload()
  }, [initialDocuments, reload])

  const upload = useCallback(async (files: File[]) => {
    const accepted = files.filter(isAccepted)
    const rejected = files.filter((file) => !isAccepted(file))
    if (rejected.length > 0) {
      const names = rejected.map((file) => file.name).join(', ')
      toast.error(`Формат не поддерживается: ${names}. Можно загружать PDF, DOCX, MD и TXT.`)
    }
    const tooLarge = accepted.filter((file) => file.size > MAX_FILE_SIZE)
    for (const file of tooLarge) toast.error(`Файл ${file.name} больше 20 МБ`)
    const sendable = accepted.filter((file) => file.size <= MAX_FILE_SIZE)
    if (sendable.length === 0) return

    const pending = sendable.map((file) => ({ id: ++uploadSeq.current, name: file.name, file }))
    setUploads((prev) => [...prev, ...pending.map(({ id, name }) => ({ id, name }))])

    for (const item of pending) {
      const toastId = toast.loading(`Загружаю ${item.name}...`)
      try {
        const result = await uploadDocuments([item.file])
        setDocuments((prev) => result.reduce(merge, prev ?? []))
        setLoadError(null)
        toast.success(`Документ «${item.name}» загружен`, { id: toastId })
      } catch (err) {
        toast.error(errorText(err, `Не удалось загрузить ${item.name}`), { id: toastId })
      } finally {
        setUploads((prev) => prev.filter((pending) => pending.id !== item.id))
      }
    }
  }, [])

  const remove = useCallback(async (name: string) => {
    try {
      await deleteDocument(name)
      setDocuments((prev) => (prev ?? []).filter((item) => item.name !== name))
      toast.success(`Документ «${name}» удалён`)
      return true
    } catch (err) {
      toast.error(errorText(err, `Не удалось удалить ${name}`))
      return false
    }
  }, [])

  const value = useMemo<DocumentsState>(
    () => ({ documents, uploads, loadError, reload, upload, remove }),
    [documents, uploads, loadError, reload, upload, remove],
  )
  return <DocumentsContext.Provider value={value}>{children}</DocumentsContext.Provider>
}
