const BLOCK_START = /^(\d+(\.\d+)*[.)]\s|[A-Za-zА-Яа-яЁё]\)\s|[-•*–]\s)/
const HYPHEN_BREAK = /[A-Za-zА-Яа-яЁё]-$/
const LOWERCASE_START = /^[a-zа-яё]/
const SENTENCE_END = /[.!?:;]$/
const CAPITAL_OR_DIGIT = /^[A-ZА-ЯЁ0-9«"]/

export function reflowPdfText(text: string): string {
  const out: string[] = []
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    const prev = out.length > 0 ? out[out.length - 1] : null
    const startsBlock =
      prev === null ||
      prev === '' ||
      line === '' ||
      BLOCK_START.test(line) ||
      (SENTENCE_END.test(prev) && CAPITAL_OR_DIGIT.test(line))
    if (startsBlock) out.push(line)
    else if (HYPHEN_BREAK.test(prev) && LOWERCASE_START.test(line.trimStart()))
      out[out.length - 1] = `${prev.slice(0, -1)}${line.trimStart()}`
    else out[out.length - 1] = `${prev} ${line.trimStart()}`
  }
  return out.join('\n')
}
