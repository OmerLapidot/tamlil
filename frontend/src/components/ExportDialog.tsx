import { useRef, useState } from 'react'
import { api } from '../api/client'
import { bodySha256Hex } from '../api/sign'
import { useEditor } from '../state/store'

export function ExportDialog({ recordingId }: { recordingId: string }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [format, setFormat] = useState<'docx' | 'pdf'>('docx')
  const [timestamps, setTimestamps] = useState(true)
  const [speakers, setSpeakers] = useState(true)
  const [busy, setBusy] = useState(false)
  const dirty = useEditor((s) => s.dirty)
  const saveState = useEditor((s) => s.saveState)
  const savePending = dirty || saveState === 'saving'

  const run = async () => {
    setBusy(true)
    try {
      const body = JSON.stringify({ format, includeTimestamps: timestamps, includeSpeakers: speakers })
      const res = await fetch(api.exportUrl(recordingId), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-amz-content-sha256': await bodySha256Hex(body),
        },
        body,
      })
      if (!res.ok) throw new Error(String(res.status))
      const blob = await res.blob()
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `תמלול.${format}`
      a.click()
      URL.revokeObjectURL(a.href)
      ref.current?.close()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button onClick={() => ref.current?.showModal()}>ייצוא</button>
      <dialog ref={ref}>
        <h3>ייצוא תמלול</h3>
        <p>
          <label><input type="radio" name="export-format" checked={format === 'docx'} onChange={() => setFormat('docx')} /> Word (DOCX)</label>{' '}
          <label><input type="radio" name="export-format" checked={format === 'pdf'} onChange={() => setFormat('pdf')} /> PDF</label>
        </p>
        <p><label><input type="checkbox" checked={timestamps} onChange={(e) => setTimestamps(e.target.checked)} /> חותמות זמן</label></p>
        <p><label><input type="checkbox" checked={speakers} onChange={(e) => setSpeakers(e.target.checked)} /> שמות דוברים</label></p>
        <button onClick={run} disabled={busy || savePending || saveState === 'conflict'}>
          {busy ? 'מייצא…' : saveState === 'conflict' ? 'לא נשמר — יש לטעון מחדש' : savePending ? 'ממתין לשמירה…' : 'הורדה'}
        </button>{' '}
        <button onClick={() => ref.current?.close()}>ביטול</button>
      </dialog>
    </>
  )
}
