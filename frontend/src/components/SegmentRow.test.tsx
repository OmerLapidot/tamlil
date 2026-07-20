import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { Transcript } from '../types'
import { useEditor } from '../state/store'
import { SegmentRow, SPEAKER_COLORS } from './SegmentRow'

function loadFixture(): void {
  const transcript: Transcript = {
    version: 1,
    speakers: { S0: 'דובר 1', S1: 'דובר 2' },
    segments: [
      { id: 'a', start: 0, end: 2, speaker: 'S0', text: 'שלום עולם', confidence: 1 },
      { id: 'b', start: 2, end: 4, speaker: 'S0', text: 'מה נשמע', confidence: 1 },
    ],
  }
  useEditor.getState().load({ id: 'r', title: 't', durationSec: 4, audioUrl: '/x' }, transcript)
}

beforeEach(() => {
  loadFixture()
})

afterEach(() => {
  cleanup()
})

describe('SegmentRow speaker chip', () => {
  it('renders a solid chip select at a turn boundary (showChip=true)', () => {
    const { transcript } = useEditor.getState()
    const seg = transcript!.segments[0]
    render(<SegmentRow seg={seg} color={SPEAKER_COLORS[0]} active={false} showChip={true} speakers={transcript!.speakers} />)

    const select = screen.getByRole('combobox') as HTMLSelectElement
    expect(select.className).toBe('chip')
    expect(select.value).toBe('S0')
  })

  it('renders a ghost chip select on a mid-turn row (showChip=false), and changing it reassigns the speaker in the store', () => {
    const { transcript } = useEditor.getState()
    const seg = transcript!.segments[1] // mid-turn: same speaker as row above
    render(<SegmentRow seg={seg} color={SPEAKER_COLORS[0]} active={false} showChip={false} speakers={transcript!.speakers} />)

    const select = screen.getByRole('combobox') as HTMLSelectElement
    expect(select.className).toBe('chip ghost')
    expect(select.value).toBe('S0')

    fireEvent.change(select, { target: { value: 'S1' } })

    expect(useEditor.getState().transcript!.segments[1].speaker).toBe('S1')
  })
})
