import { describe, expect, it } from 'vitest'
import { ACCEPTED_EXTENSIONS, isAccepted } from './files'

const makeFile = (name: string) => new File(['x'], name)

describe('isAccepted', () => {
  it('accepts supported extensions case-insensitively', () => {
    for (const name of ['a.PDF', 'b.docx', 'c.md', 'd.txt']) {
      expect(isAccepted(makeFile(name))).toBe(true)
    }
  })

  it('rejects other files', () => {
    for (const name of ['e.doc', 'f.png', 'pdf', 'g.pdf.exe']) {
      expect(isAccepted(makeFile(name))).toBe(false)
    }
  })

  it('exposes the extension list', () => {
    expect(ACCEPTED_EXTENSIONS).toEqual(['.pdf', '.docx', '.md', '.txt'])
  })
})
