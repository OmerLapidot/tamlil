import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { Transcript } from '../types'
import { useEditor } from '../state/store'
import { SpeakerLegend } from './SpeakerLegend'

function loadFixture(): void {
  const transcript: Transcript = {
    version: 1,
    speakers: { S0: 'דובר 1', S1: 'דובר 2' },
    segments: [],
  }
  useEditor.getState().load({ id: 'r', title: 't', durationSec: 4, audioUrl: '/x' }, transcript)
}

beforeEach(() => {
  loadFixture()
})

afterEach(() => {
  cleanup()
})

describe('SpeakerLegend inline rename', () => {
  it('opens an inline input with the current speaker name when the chip is clicked', () => {
    render(<SpeakerLegend />)
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))

    const input = screen.getByRole('textbox')
    expect(input).toHaveProperty('value', 'דובר 1')
  })

  it('commits a trimmed name on Enter, updates the store, and closes the input', () => {
    render(<SpeakerLegend />)
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    const input = screen.getByRole('textbox')

    fireEvent.change(input, { target: { value: '  עו"ד כהן  ' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(useEditor.getState().transcript!.speakers.S0).toBe('עו"ד כהן')
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByRole('button', { name: 'עו"ד כהן ✎' })).toBeTruthy()
  })

  it('discards the edit and closes the input on Escape', () => {
    render(<SpeakerLegend />)
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    const input = screen.getByRole('textbox')

    fireEvent.change(input, { target: { value: 'שינוי שלא יישמר' } })
    fireEvent.keyDown(input, { key: 'Escape' })

    expect(useEditor.getState().transcript!.speakers.S0).toBe('דובר 1')
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByRole('button', { name: 'דובר 1 ✎' })).toBeTruthy()
  })

  it('resets the blur guard when a new edit session opens so a later blur-commit is not lost', () => {
    render(<SpeakerLegend />)

    // Session 1: open, then cancel with Escape. In jsdom (and embedded
    // browsers) removing the focused input does NOT fire a native blur, so
    // the internal skip-blur guard would stay armed into the next session.
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'לא יישמר' } })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' })
    // Escape left the store untouched and closed the editor.
    expect(useEditor.getState().transcript!.speakers.S0).toBe('דובר 1')
    expect(screen.queryByRole('textbox')).toBeNull()

    // Session 2: reopen, type, and commit via blur (click-away).
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: 'עו"ד לוי' } })
    fireEvent.blur(input)

    // The guard must have been reset when session 2 opened, so this blur
    // commits the rename instead of being silently swallowed.
    expect(useEditor.getState().transcript!.speakers.S0).toBe('עו"ד לוי')
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('closes the open rename input when the transcript is reloaded (conflict reload)', () => {
    render(<SpeakerLegend />)
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    expect(screen.getByRole('textbox')).toBeTruthy()

    // A conflict reload replaces the transcript out from under the open editor.
    const freshTranscript: Transcript = {
      version: 2,
      speakers: { S0: 'דובר 1', S1: 'דובר 2' },
      segments: [],
    }
    act(() => {
      useEditor.getState().load({ id: 'r', title: 't', durationSec: 4, audioUrl: '/x' }, freshTranscript)
    })

    // The input must be gone — otherwise its stale defaultValue could be
    // written back over the freshly-loaded transcript on the next blur/Enter.
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('ignores a whitespace-only name on Enter and leaves the speaker unchanged', () => {
    render(<SpeakerLegend />)
    fireEvent.click(screen.getByRole('button', { name: 'דובר 1 ✎' }))
    const input = screen.getByRole('textbox')

    fireEvent.change(input, { target: { value: '   ' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(useEditor.getState().transcript!.speakers.S0).toBe('דובר 1')
    expect(screen.queryByRole('textbox')).toBeNull()
  })
})
