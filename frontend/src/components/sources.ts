import { sameSource } from '@/lib/citations'
import type { Source } from '@/lib/types'

export function uniqueSources(sources: Source[]): Source[] {
  return sources.filter((source, index) => sources.findIndex((other) => sameSource(other, source)) === index)
}
