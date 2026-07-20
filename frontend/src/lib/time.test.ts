import { describe, expect, it } from 'vitest'
import { activeSegmentIndex, fmtTime } from './time'

describe('fmtTime', () => {
  it('formats minutes and hours', () => {
    expect(fmtTime(0)).toBe('00:00')
    expect(fmtTime(75)).toBe('01:15')
    expect(fmtTime(3675)).toBe('1:01:15')
  })
})

describe('activeSegmentIndex', () => {
  const segs = [{ start: 0 }, { start: 5 }, { start: 12 }]
  it('finds last segment started before t', () => {
    expect(activeSegmentIndex(segs, 0)).toBe(0)
    expect(activeSegmentIndex(segs, 4.9)).toBe(0)
    expect(activeSegmentIndex(segs, 5)).toBe(1)
    expect(activeSegmentIndex(segs, 100)).toBe(2)
  })
  it('returns -1 before first segment or when empty', () => {
    expect(activeSegmentIndex([{ start: 3 }], 1)).toBe(-1)
    expect(activeSegmentIndex([], 1)).toBe(-1)
  })
})
