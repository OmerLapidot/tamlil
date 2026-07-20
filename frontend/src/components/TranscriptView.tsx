import { useEffect, useMemo, useRef } from 'react'
import { activeSegmentIndex } from '../lib/time'
import { useEditor } from '../state/store'
import { SegmentRow, SPEAKER_COLORS } from './SegmentRow'

export function TranscriptView() {
  const transcript = useEditor((s) => s.transcript)
  const currentTime = useEditor((s) => s.currentTime)
  const autoScroll = useEditor((s) => s.autoScroll)
  const containerRef = useRef<HTMLDivElement>(null)

  const speakerOrder = useMemo(
    () => Object.keys(transcript?.speakers ?? {}),
    [transcript?.speakers])
  const activeIdx = transcript
    ? activeSegmentIndex(transcript.segments, currentTime) : -1

  useEffect(() => {
    if (!autoScroll || activeIdx < 0 || !transcript) return
    if (containerRef.current?.contains(document.activeElement)) return // editing — don't yank
    const id = transcript.segments[activeIdx]?.id
    containerRef.current?.querySelector(`[data-segid="${id}"]`)
      ?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [activeIdx, autoScroll, transcript])

  if (!transcript) return null
  return (
    <div ref={containerRef}>
      {transcript.segments.map((seg, i) => (
        <SegmentRow key={seg.id} seg={seg}
          color={SPEAKER_COLORS[speakerOrder.indexOf(seg.speaker) % SPEAKER_COLORS.length]}
          active={i === activeIdx}
          showChip={i === 0 || transcript.segments[i - 1].speaker !== seg.speaker}
          speakers={transcript.speakers}
        />
      ))}
    </div>
  )
}
