import { create } from 'zustand'
import type { RecordingMeta, Transcript } from '../types'

interface EditorState {
  recording: RecordingMeta | null
  transcript: Transcript | null
  dirty: boolean
  saveState: 'idle' | 'saving' | 'saved' | 'conflict'
  currentTime: number
  pendingSeek: number | null
  autoScroll: boolean
  load: (rec: RecordingMeta, tr: Transcript) => void
  setCurrentTime: (t: number) => void
  requestSeek: (t: number) => void
  clearSeek: () => void
  toggleAutoScroll: () => void
  updateSegmentText: (id: string, text: string) => void
  setSegmentSpeaker: (id: string, speakerId: string) => void
  renameSpeaker: (speakerId: string, name: string) => void
  mergeWithPrevious: (id: string) => void
  splitSegment: (id: string, charOffset: number) => void
  setSaveState: (s: EditorState['saveState']) => void
  markSaved: (version: number, saved: Transcript) => void
}

function mutate(state: EditorState, fn: (tr: Transcript) => boolean | undefined) {
  if (!state.transcript) return {}
  const tr = structuredClone(state.transcript)
  if (fn(tr) !== true) return {}
  return { transcript: tr, dirty: true }
}

export const useEditor = create<EditorState>((set) => ({
  recording: null,
  transcript: null,
  dirty: false,
  saveState: 'idle',
  currentTime: 0,
  pendingSeek: null,
  autoScroll: true,
  load: (recording, transcript) =>
    set({ recording, transcript, dirty: false, saveState: 'idle', currentTime: 0, pendingSeek: null }),
  setCurrentTime: (currentTime) => set({ currentTime }),
  requestSeek: (pendingSeek) => set({ pendingSeek }),
  clearSeek: () => set({ pendingSeek: null }),
  toggleAutoScroll: () => set((s) => ({ autoScroll: !s.autoScroll })),
  updateSegmentText: (id, text) =>
    set((s) => mutate(s, (tr) => {
      const seg = tr.segments.find((x) => x.id === id)
      if (!seg) return false
      seg.text = text
      return true
    })),
  setSegmentSpeaker: (id, speakerId) =>
    set((s) => mutate(s, (tr) => {
      const seg = tr.segments.find((x) => x.id === id)
      if (!seg) return false
      seg.speaker = speakerId
      return true
    })),
  renameSpeaker: (speakerId, name) =>
    set((s) => mutate(s, (tr) => {
      tr.speakers[speakerId] = name
      return true
    })),
  mergeWithPrevious: (id) =>
    set((s) => mutate(s, (tr) => {
      const i = tr.segments.findIndex((x) => x.id === id)
      if (i <= 0) return false
      const prev = tr.segments[i - 1]
      const cur = tr.segments[i]
      prev.text = `${prev.text} ${cur.text}`.trim()
      prev.end = cur.end
      prev.confidence = Math.min(prev.confidence, cur.confidence)
      tr.segments.splice(i, 1)
      return true
    })),
  splitSegment: (id, charOffset) =>
    set((s) => mutate(s, (tr) => {
      const i = tr.segments.findIndex((x) => x.id === id)
      if (i < 0) return false
      const seg = tr.segments[i]
      const before = seg.text.slice(0, charOffset).trim()
      const after = seg.text.slice(charOffset).trim()
      if (!before || !after) return false
      const ratio = before.length / (before.length + after.length)
      const mid = Number((seg.start + (seg.end - seg.start) * ratio).toFixed(2))
      const next = { ...seg, id: crypto.randomUUID().slice(0, 8), start: mid, text: after }
      seg.text = before
      seg.end = mid
      tr.segments.splice(i + 1, 0, next)
      return true
    })),
  setSaveState: (saveState) => set({ saveState }),
  markSaved: (version, saved) =>
    set((s) => {
      // The PUT snapshot is current only if no edit landed while it was in flight.
      const stillCurrent = s.transcript === saved
      return {
        transcript: s.transcript ? { ...s.transcript, version } : null,
        dirty: stillCurrent ? false : s.dirty,
        saveState: stillCurrent ? 'saved' : 'idle',
      }
    }),
}))
