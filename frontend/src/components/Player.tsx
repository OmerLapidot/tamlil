import { useEffect, useRef } from 'react'
import { fmtTime } from '../lib/time'
import { useEditor } from '../state/store'

export function Player({ audioUrl }: { audioUrl: string }) {
  const ref = useRef<HTMLAudioElement>(null)
  const currentTime = useEditor((s) => s.currentTime)
  const pendingSeek = useEditor((s) => s.pendingSeek)
  const setCurrentTime = useEditor((s) => s.setCurrentTime)
  const clearSeek = useEditor((s) => s.clearSeek)

  useEffect(() => {
    const a = ref.current
    if (a && pendingSeek !== null) {
      a.currentTime = pendingSeek
      a.play().catch(() => {})
      clearSeek()
    }
  }, [pendingSeek, clearSeek])

  const skip = (d: number) => { if (ref.current) ref.current.currentTime += d }

  return (
    <div className="player-bar">
      <audio ref={ref} src={audioUrl} onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        controls style={{ flex: 1 }} />
      <button onClick={() => skip(-5)} title="אחורה 5 שניות">↻5</button>
      <button onClick={() => skip(5)} title="קדימה 5 שניות">5↺</button>
      <select defaultValue="1" onChange={(e) => { if (ref.current) ref.current.playbackRate = Number(e.target.value) }}>
        {['0.75', '1', '1.25', '1.5', '2'].map((r) => <option key={r} value={r}>{r}×</option>)}
      </select>
      <span className="time">{fmtTime(currentTime)}</span>
    </div>
  )
}
