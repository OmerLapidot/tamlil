import { memo, useRef } from 'react'
import type { CSSProperties } from 'react'
import { fmtTime } from '../lib/time'
import { useEditor } from '../state/store'
import type { Segment } from '../types'

export const SPEAKER_COLORS = ['#2563eb', '#dc2626', '#059669', '#7c3aed', '#d97706', '#0891b2']

export const SegmentRow = memo(function SegmentRow({ seg, color, active, showChip, speakers }:
  { seg: Segment; color: string; active: boolean; showChip: boolean; speakers: Record<string, string> }) {
  const requestSeek = useEditor((s) => s.requestSeek)
  const updateSegmentText = useEditor((s) => s.updateSegmentText)
  const setSegmentSpeaker = useEditor((s) => s.setSegmentSpeaker)
  const mergeWithPrevious = useEditor((s) => s.mergeWithPrevious)
  const splitSegment = useEditor((s) => s.splitSegment)
  const original = useRef(seg.text)

  return (
    <div className={`seg-row${active ? ' active' : ''}`} data-segid={seg.id}>
      <button className="ts-btn" onClick={() => requestSeek(seg.start)}>{fmtTime(seg.start)}</button>
      <span style={{ minWidth: 110 }}>
        <select className={`chip${showChip ? '' : ' ghost'}`} style={{ ['--dot' as string]: color } as CSSProperties} value={seg.speaker}
          onChange={(e) => setSegmentSpeaker(seg.id, e.target.value)}>
          {Object.entries(speakers).map(([id, name]) => (
            <option key={id} value={id}>{name}</option>
          ))}
        </select>
      </span>
      <div
        className={`seg-text${seg.confidence < 0.75 ? ' low-conf' : ''}`}
        contentEditable
        suppressContentEditableWarning
        dir="rtl"
        onFocus={(e) => { original.current = e.currentTarget.textContent ?? '' }}
        onBlur={(e) => {
          const text = (e.currentTarget.textContent ?? '').trim()
          if (text && text !== seg.text) updateSegmentText(seg.id, text)
          else e.currentTarget.textContent = seg.text
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur() }
          if (e.key === 'Escape') {
            e.currentTarget.textContent = original.current
            e.currentTarget.blur()
          }
        }}
      >
        {seg.text}
      </div>
      <span className="row-ops">
        <span className="tip" data-tip="מיזוג עם הקטע הקודם — מצרף את הטקסט של השורה לשורה שמעליה">
          <button title="מזג עם הקטע הקודם" onClick={() => mergeWithPrevious(seg.id)}>⤴</button>
        </span>
        <span className="tip" data-tip="פיצול הקטע לשניים בנקודת הסמן — הצב את הסמן בטקסט ולחץ">
          <button title="פצל בנקודת הסמן" onClick={() => {
            const sel = window.getSelection()
            if (sel?.anchorNode && sel.anchorOffset > 0) splitSegment(seg.id, sel.anchorOffset)
          }}>✂</button>
        </span>
      </span>
    </div>
  )
})
