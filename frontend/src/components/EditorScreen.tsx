import { useEffect } from 'react'
import { api, ConflictError } from '../api/client'
import { useEditor } from '../state/store'
import { Player } from './Player'
import { TranscriptView } from './TranscriptView'
import { SpeakerLegend } from './SpeakerLegend'
import { ExportDialog } from './ExportDialog'
import { UserBadge } from './UserBadge'
import type { RecordingMeta } from '../types'

export function EditorScreen({ recording, onBack }: { recording: RecordingMeta; onBack: () => void }) {
  const transcript = useEditor((s) => s.transcript)
  const loaded = useEditor((s) => s.recording)
  const autoScroll = useEditor((s) => s.autoScroll)
  const toggleAutoScroll = useEditor((s) => s.toggleAutoScroll)
  const load = useEditor((s) => s.load)
  const dirty = useEditor((s) => s.dirty)
  const saveState = useEditor((s) => s.saveState)
  const setSaveState = useEditor((s) => s.setSaveState)
  const markSaved = useEditor((s) => s.markSaved)

  useEffect(() => {
    api.getTranscript(recording.id).then((tr) => load(recording, tr))
  }, [recording, load])

  useEffect(() => {
    if (!dirty || saveState === 'conflict') return
    const t = setTimeout(async () => {
      if (useEditor.getState().saveState === 'saving') return
      const snapshot = useEditor.getState().transcript
      if (!snapshot) return
      setSaveState('saving')
      try {
        const { version } = await api.putTranscript(recording.id, snapshot)
        markSaved(version, snapshot)
      } catch (e) {
        setSaveState(e instanceof ConflictError ? 'conflict' : 'idle')
      }
    }, 2000)
    return () => clearTimeout(t)
  }, [dirty, transcript, saveState, recording.id, setSaveState, markSaved])

  if (!transcript || loaded?.id !== recording.id) return <p>טוען…</p>
  return (
    <div>
      <div className="player-bar">
        <button onClick={onBack}>→</button>
        <Player audioUrl={recording.audioUrl} />
        <label>
          <input type="checkbox" checked={autoScroll} onChange={toggleAutoScroll} /> גלילה אוטומטית
        </label>
        <ExportDialog recordingId={recording.id} />
        <span className="save-state">
          {saveState === 'saving' ? 'שומר…' : saveState === 'saved' ? 'נשמר ✓' : ''}
        </span>
      </div>
      <h2>{recording.title}</h2>
      <UserBadge />
      {saveState === 'conflict' && (
        <div className="conflict-banner">
          <span>הקלטה זו נערכה גם בחלון אחר — יש לטעון מחדש</span>
          <button onClick={() => api.getTranscript(recording.id).then((tr) => load(recording, tr))}>
            טען מחדש
          </button>
        </div>
      )}
      <SpeakerLegend />
      <TranscriptView />
    </div>
  )
}
