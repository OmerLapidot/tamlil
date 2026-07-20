import { beforeEach, describe, expect, it } from 'vitest'
import type { Transcript } from '../types'
import { useEditor } from './store'

const tr = (): Transcript => ({
  version: 1,
  speakers: { S0: 'דובר 1', S1: 'דובר 2' },
  segments: [
    { id: 'a', start: 0, end: 2, speaker: 'S0', text: 'שלום עולם', confidence: 1 },
    { id: 'b', start: 2, end: 4, speaker: 'S1', text: 'מה נשמע', confidence: 1 },
  ],
})

beforeEach(() => {
  useEditor.getState().load(
    { id: 'r', title: 't', durationSec: 4, audioUrl: '/x' }, tr())
})

describe('editing actions', () => {
  it('updates text and marks dirty', () => {
    useEditor.getState().updateSegmentText('a', 'שלום רב')
    const s = useEditor.getState()
    expect(s.transcript!.segments[0].text).toBe('שלום רב')
    expect(s.dirty).toBe(true)
  })

  it('renames speaker globally', () => {
    useEditor.getState().renameSpeaker('S0', 'עו"ד כהן')
    expect(useEditor.getState().transcript!.speakers.S0).toBe('עו"ד כהן')
  })

  it('merges into previous segment', () => {
    useEditor.getState().mergeWithPrevious('b')
    const segs = useEditor.getState().transcript!.segments
    expect(segs).toHaveLength(1)
    expect(segs[0]).toMatchObject({ id: 'a', start: 0, end: 4, text: 'שלום עולם מה נשמע' })
  })

  it('splits a segment at char offset with proportional time', () => {
    useEditor.getState().splitSegment('a', 5) // "שלום " | "עולם" (10 chars total)
    const segs = useEditor.getState().transcript!.segments
    expect(segs).toHaveLength(3)
    expect(segs[0].text).toBe('שלום')
    expect(segs[1].text).toBe('עולם')
    expect(segs[1].start).toBeCloseTo(1.0)
    expect(segs[1].speaker).toBe('S0')
  })

  it('markSaved stores new version and clears dirty', () => {
    useEditor.getState().updateSegmentText('a', 'x')
    const snapshot = useEditor.getState().transcript!
    useEditor.getState().markSaved(2, snapshot)
    const s = useEditor.getState()
    expect(s.transcript!.version).toBe(2)
    expect(s.dirty).toBe(false)
    expect(s.saveState).toBe('saved')
  })

  it('markSaved with a stale snapshot keeps dirty so the newer edit still saves', () => {
    useEditor.getState().updateSegmentText('a', 'גרסה ראשונה')
    const snapshotA = useEditor.getState().transcript!
    useEditor.getState().updateSegmentText('a', 'גרסה שנייה') // edit lands while PUT of A is in flight
    useEditor.getState().markSaved(2, snapshotA)
    const s = useEditor.getState()
    expect(s.transcript!.version).toBe(2)
    expect(s.dirty).toBe(true)
    expect(s.saveState).toBe('idle')
  })

  it('mergeWithPrevious on the first segment is a no-op', () => {
    const before = useEditor.getState().transcript
    useEditor.getState().mergeWithPrevious('a')
    const s = useEditor.getState()
    expect(s.dirty).toBe(false)
    expect(s.transcript).toBe(before)
  })

  it('updateSegmentText with an unknown id is a no-op', () => {
    useEditor.getState().updateSegmentText('nope', 'x')
    expect(useEditor.getState().dirty).toBe(false)
  })
})
