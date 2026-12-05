import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { CircleAlert, ExternalLink, FileText } from 'lucide-react'
import Markdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Button } from '@/components/ui/button'
import { buttonVariants } from '@/components/ui/button-variants'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { ApiError, documentFileUrl } from '@/lib/api'
import { sameSource } from '@/lib/citations'
import { reflowPdfText } from '@/lib/reflow'
import type { DocumentContent, DocumentPart, Source } from '@/lib/types'
import { cn } from '@/lib/utils'
import type { ViewerRequest } from '@/state/viewer'
import { uniqueSources } from './sources'

const HIGHLIGHT_MS = 1500
const LOAD_ERROR = 'Не удалось открыть документ'

const FORMAT_LABELS: Record<string, string> = {
  pdf: 'PDF',
  docx: 'DOCX',
  md: 'Markdown',
  txt: 'TXT',
}

function formatLabel(name: string, content: DocumentContent | null): string {
  const format = content?.format ?? name.split('.').pop()?.toLowerCase() ?? ''
  return FORMAT_LABELS[format] ?? format.toUpperCase()
}

function tocLabel(part: DocumentPart): string {
  if (part.page !== null) return `Стр. ${part.page}`
  return part.section ?? 'Начало'
}

function refLabel(src: Source): string {
  if (src.page !== null) return `стр. ${src.page}`
  return `«${src.section}»`
}

function findPart(parts: DocumentPart[], target: Source | null): number {
  if (!target) return -1
  if (target.page !== null) return parts.findIndex((part) => part.page === target.page)
  if (target.section !== null) return parts.findIndex((part) => part.section === target.section)
  return -1
}

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

const markdownComponents: Components = {
  a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
  table: ({ node: _node, ...props }) => (
    <div className="table-wrap">
      <table {...props} />
    </div>
  ),
}
const remarkPlugins = [remarkGfm]

type LoadState = { key: string; name: string; content: DocumentContent | null; error: string | null }

function Part({
  part,
  index,
  format,
  register,
}: {
  part: DocumentPart
  index: number
  format: DocumentContent['format']
  register(index: number, element: HTMLElement | null): void
}) {
  const headingId = useId()
  const title = part.page !== null ? `Страница ${part.page}` : part.section
  return (
    <section
      ref={(element) => register(index, element)}
      aria-labelledby={title ? headingId : undefined}
      aria-label={title ? undefined : format === 'txt' ? 'Текст' : 'Начало'}
      className={cn(
        '-mx-3 scroll-mt-3 rounded-xl px-3 py-3 transition-colors duration-700 ease-out motion-reduce:transition-none data-highlighted:bg-brand-soft data-highlighted:duration-150',
      )}
    >
      {part.page !== null && (
        <h3 id={headingId} className="mb-2 text-xs font-medium text-muted-foreground">
          {title}
        </h3>
      )}
      {part.page === null && part.section && (
        <h3 id={headingId} className="mb-2 text-base leading-snug font-semibold text-foreground">
          {title}
        </h3>
      )}
      {format === 'md' ? (
        <div className="markdown">
          <Markdown remarkPlugins={remarkPlugins} components={markdownComponents}>
            {part.text}
          </Markdown>
        </div>
      ) : (
        <p className="leading-7 break-words whitespace-pre-wrap">
          {format === 'pdf' ? reflowPdfText(part.text) : part.text}
        </p>
      )}
    </section>
  )
}

function Skeleton() {
  return (
    <div role="status" aria-label="Загрузка документа" className="space-y-3 py-3">
      {['w-1/3', 'w-full', 'w-11/12', 'w-full', 'w-4/5', 'w-1/4', 'w-full', 'w-10/12'].map((widthClass, index) => (
        <div
          key={index}
          className={cn('h-4 animate-pulse rounded bg-muted motion-reduce:animate-none', widthClass, index === 5 && 'mt-7')}
        />
      ))}
    </div>
  )
}

export function DocumentViewer({
  request,
  load,
  onSelect,
  onClose,
}: {
  request: ViewerRequest | null
  load(name: string): Promise<DocumentContent>
  onSelect(target: Source): void
  onClose(): void
}) {
  const [shown, setShown] = useState<ViewerRequest | null>(request)
  if (request !== null && request !== shown) setShown(request)

  const [state, setState] = useState<LoadState>({ key: '', name: '', content: null, error: null })
  const [attempt, setAttempt] = useState(0)
  const partRefs = useRef<(HTMLElement | null)[]>([])
  const bodyRef = useRef<HTMLDivElement>(null)

  const name = request?.name
  const key = request ? `${request.name}#${request.openId}#${attempt}` : null
  useEffect(() => {
    if (name === undefined || key === null) return
    let cancelled = false
    load(name).then(
      (content) => {
        if (!cancelled) setState({ key, name, content, error: null })
      },
      (err: unknown) => {
        if (!cancelled) {
          setState({ key, name, content: null, error: err instanceof ApiError ? err.message : LOAD_ERROR })
        }
      },
    )
    return () => {
      cancelled = true
    }
  }, [name, key, load])

  const sameDocument = shown !== null && state.name === shown.name
  const loading = key !== null && state.key !== key
  const content = sameDocument ? state.content : null
  const error = sameDocument && !loading ? state.error : null

  const register = useCallback((index: number, element: HTMLElement | null) => {
    partRefs.current[index] = element
  }, [])

  const scrollToPart = useCallback((index: number) => {
    partRefs.current[index]?.scrollIntoView({
      block: 'start',
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    })
  }, [])

  const target = request?.target ?? null
  const focusId = request?.focusId
  useEffect(() => {
    if (!content || focusId === undefined) return
    const index = findPart(content.parts, target)
    if (index < 0) return
    scrollToPart(index)
    const element = partRefs.current[index]
    element?.setAttribute('data-highlighted', '')
    const timer = window.setTimeout(() => element?.removeAttribute('data-highlighted'), HIGHLIGHT_MS)
    return () => {
      window.clearTimeout(timer)
      element?.removeAttribute('data-highlighted')
    }
  }, [content, focusId, target, scrollToPart])

  const refs = shown
    ? uniqueSources(shown.refs).filter(
        (reference) => reference.source === shown.name && (reference.page !== null || reference.section !== null),
      )
    : []
  const showToc = content !== null && content.format !== 'txt' && content.parts.length > 1
  const pagesToc = content?.format === 'pdf'

  return (
    <Sheet open={request !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" initialFocus={bodyRef} className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl">
        {shown && (
          <>
            <SheetHeader className="shrink-0 gap-0 border-b px-5 pt-5 pb-4 sm:px-8">
              <div className="flex items-start gap-3 pr-10">
                <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
                  <FileText className="size-[18px]" aria-hidden />
                </span>
                <div className="min-w-0">
                  <SheetTitle className="text-base leading-snug font-semibold [overflow-wrap:anywhere]">
                    {shown.name}
                  </SheetTitle>
                  <SheetDescription className="mt-0.5">{formatLabel(shown.name, content)}</SheetDescription>
                </div>
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
                <a
                  href={documentFileUrl(shown.name)}
                  target="_blank"
                  rel="noopener"
                  className={cn(buttonVariants({ variant: 'outline', size: 'sm' }), 'pointer-coarse:h-9')}
                >
                  <ExternalLink aria-hidden />
                  Открыть оригинал
                </a>
                {refs.length > 0 && (
                  <div
                    role="group"
                    aria-label="Ссылки ответа на этот файл"
                    className="flex min-w-0 flex-wrap items-center gap-1.5"
                  >
                    <span className="text-xs text-muted-foreground" aria-hidden>
                      В ответе:
                    </span>
                    {refs.map((ref) => {
                      const active = shown.target !== null && sameSource(ref, shown.target)
                      return (
                        <button
                          key={refLabel(ref)}
                          type="button"
                          aria-current={active ? 'true' : undefined}
                          onClick={() => onSelect(ref)}
                          className={cn(
                            'max-w-full truncate rounded-md px-2 py-0.5 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none pointer-coarse:py-1.5',
                            active
                              ? 'bg-brand-soft text-brand-text'
                              : 'bg-muted text-foreground hover:bg-brand-soft hover:text-brand-text',
                          )}
                        >
                          {refLabel(ref)}
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            </SheetHeader>

            <div ref={bodyRef} tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto overscroll-contain outline-none">
              <div className="px-5 pt-4 pb-10 text-[15px] text-foreground sm:px-8">
                {error && (
                  <div
                    role="alert"
                    className="mt-2 flex flex-col items-start gap-3 rounded-xl border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm text-destructive"
                  >
                    <div className="flex items-start gap-2">
                      <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
                      <span>{error}</span>
                    </div>
                    <Button variant="outline" size="sm" onClick={() => setAttempt((previous) => previous + 1)}>
                      Повторить
                    </Button>
                  </div>
                )}
                {!error && !content && <Skeleton />}
                {content && (
                  <>
                    {showToc && (
                      <nav aria-label="Оглавление" className="border-b pt-2 pb-5">
                        <h3 className="mb-2 text-xs font-medium text-muted-foreground">Содержание</h3>
                        <ul className={cn(pagesToc ? 'flex flex-wrap gap-1.5' : 'flex flex-col')}>
                          {content.parts.map((part, partIndex) => (
                            <li key={partIndex}>
                              <button
                                type="button"
                                onClick={() => scrollToPart(partIndex)}
                                className={cn(
                                  'text-left transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                                  pagesToc
                                    ? 'rounded-md bg-muted px-2.5 py-1 text-xs tabular-nums hover:bg-brand-soft hover:text-brand-text pointer-coarse:py-2'
                                    : '-mx-2 w-[calc(100%+1rem)] rounded-lg px-2 py-1.5 text-sm text-foreground hover:bg-muted pointer-coarse:py-2.5',
                                )}
                              >
                                {tocLabel(part)}
                              </button>
                            </li>
                          ))}
                        </ul>
                      </nav>
                    )}
                    <div className={cn('flex flex-col gap-2', showToc && 'mt-3')}>
                      {content.parts.map((part, partIndex) => (
                        <Part
                          key={partIndex}
                          part={part}
                          index={partIndex}
                          format={content.format}
                          register={register}
                        />
                      ))}
                    </div>
                  </>
                )}
              </div>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
