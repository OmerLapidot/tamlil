import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent } from 'react'
import { useEditor } from '../state/store'
import { SPEAKER_COLORS } from './SegmentRow'

export function SpeakerLegend() {
  const transcript = useEditor((s) => s.transcript)
  const renameSpeaker = useEditor((s) => s.renameSpeaker)
  const [editing, setEditing] = useState<string | null>(null)
  // Guards against the native blur that CAN fire when Enter/Esc unmounts the
  // focused input, so that blur doesn't double-commit or re-commit a
  // cancelled value. It's reset when each new edit session opens (see the
  // chip onClick) rather than only inside onBlur — because embedded browsers
  // and jsdom do NOT fire blur on node removal, so an onBlur-only reset would
  // leave the guard armed and silently swallow the next session's blur-commit.
  const skipBlurRef = useRef(false)

  // Close any open rename input when the transcript identity changes (e.g. a
  // conflict reload via load()). React reuses the same <input> element across
  // renders, so an uncontrolled defaultValue would otherwise keep the stale
  // pre-reload name and a subsequent blur/Enter would write it back over the
  // freshly-loaded data. Unmounting the input on reload prevents that.
  useEffect(() => { setEditing(null) }, [transcript])

  if (!transcript) return null
  const ids = Object.keys(transcript.speakers)

  const commit = (id: string, value: string) => {
    const trimmed = value.trim()
    if (trimmed) renameSpeaker(id, trimmed)
    setEditing(null)
  }

  return (
    <div className="legend">
      {ids.map((id, i) => {
        const name = transcript.speakers[id]
        const dotStyle = { ['--dot' as string]: SPEAKER_COLORS[i % SPEAKER_COLORS.length] } as CSSProperties

        if (editing === id) {
          return (
            <input
              key={id}
              className="legend-edit"
              dir="rtl"
              autoFocus
              defaultValue={name}
              size={Math.max(6, name.length + 2)}
              onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  skipBlurRef.current = true
                  commit(id, e.currentTarget.value)
                } else if (e.key === 'Escape') {
                  e.preventDefault()
                  skipBlurRef.current = true
                  setEditing(null)
                }
              }}
              onBlur={(e) => {
                if (skipBlurRef.current) { skipBlurRef.current = false; return }
                commit(id, e.currentTarget.value)
              }}
            />
          )
        }

        return (
          <button key={id} className="chip"
            style={dotStyle}
            title="שינוי שם דובר"
            onClick={() => { skipBlurRef.current = false; setEditing(id) }}>
            {name} ✎
          </button>
        )
      })}
    </div>
  )
}
