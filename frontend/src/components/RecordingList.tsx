import { useEffect, useRef, useState } from 'react'
import { api, QuotaError } from '../api/client'
import { fmtTime } from '../lib/time'
import { UserBadge } from './UserBadge'
import type { RecordingMeta } from '../types'

// Client-side nag only — matches the backend's default TAMLIL_QUOTA_MAX_HOURS.
// The server (and, in Phase B, the transcription worker) is the real source
// of truth; this is just an early heads-up so the user isn't surprised later.
const WARN_HOURS = 2
const ACCEPT = 'audio/*,.m4a,.mp3,.wav,.ogg,.opus'

/** Best-effort, fire-and-forget: probes the file's duration via a detached
 * <audio> element and alerts if it looks too long. Never blocks or rejects
 * the upload — if the browser can't read the duration, we just say nothing. */
function warnIfTooLong(file: File) {
  try {
    if (typeof URL.createObjectURL !== 'function') return
    const url = URL.createObjectURL(file)
    const audio = document.createElement('audio')
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => {
      URL.revokeObjectURL(url)
      if (Number.isFinite(audio.duration) && audio.duration > WARN_HOURS * 3600) {
        alert(`שימו לב: ההקלטה ארוכה מ-${WARN_HOURS} שעות וייתכן שהשרת ידחה אותה.`)
      }
    }
    audio.onerror = () => URL.revokeObjectURL(url)
    audio.src = url
  } catch {
    /* best-effort only */
  }
}

/** Small "✕" affordance shared by all row kinds — including `processing`,
 * since a stuck job (worker crash, no status update) has no other recovery
 * path in Phase A than delete + re-upload (see the design doc's known
 * limitation). */
function DeleteButton({ onDelete }: { onDelete: () => void }) {
  return (
    <button
      type="button"
      className="rec-delete"
      title="מחיקה"
      aria-label="מחיקת ההקלטה"
      onClick={onDelete}
    >
      ✕
    </button>
  )
}

export function RecordingList({ onOpen }: { onOpen: (rec: RecordingMeta) => void }) {
  const [recs, setRecs] = useState<RecordingMeta[]>([])
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  function refresh() {
    return api.listRecordings().then(setRecs).catch(() => setError('שגיאה בטעינת ההקלטות'))
  }

  useEffect(() => {
    refresh()
  }, [])

  // While any recording is still processing, poll for status changes.
  useEffect(() => {
    if (!recs.some((r) => r.status === 'processing')) return
    const id = setInterval(() => {
      api.listRecordings().then(setRecs).catch(() => {})
    }, 5000)
    return () => clearInterval(id)
  }, [recs])

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = '' // allow re-selecting the same file later
    if (!file) return

    warnIfTooLong(file)

    setUploading(true)
    setError('')
    try {
      const contentType = file.type || 'application/octet-stream'
      const { rid, uploadUrl } = await api.presignUpload({ filename: file.name, contentType })
      if (uploadUrl) {
        const res = await api.uploadToS3(uploadUrl, file)
        if (!res.ok) throw new Error(`upload failed: ${res.status}`)
      }
      await api.startTranscribe(rid, file.name)
      await refresh()
    } catch (err) {
      if (err instanceof QuotaError) {
        alert('הגעת למכסה — יש למחוק הקלטה קיימת')
      } else {
        setError('שגיאה בהעלאת ההקלטה')
      }
    } finally {
      setUploading(false)
    }
  }

  async function handleDelete(rid: string) {
    if (!window.confirm('למחוק את ההקלטה? הפעולה בלתי הפיכה.')) return
    try {
      await api.deleteRecording(rid)
      await refresh()
    } catch {
      setError('שגיאה במחיקת ההקלטה')
    }
  }

  return (
    <div>
      <h1>תמליל</h1>
      <UserBadge />
      <div className="rec-list-header">
        <button
          type="button"
          className="new-rec-btn"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
        >
          {uploading ? 'מעלה…' : '＋ הקלטה חדשה'}
        </button>
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT}
          className="visually-hidden"
          onChange={handleFileChange}
          aria-label="בחירת קובץ שמע להעלאה"
        />
      </div>
      {error && <p>{error}</p>}
      {recs.map((r) => {
        const status = r.status ?? 'ready'

        if (status === 'processing') {
          return (
            <div key={r.id} className="rec-row">
              <div className="rec-card rec-card--processing" aria-busy="true">
                <strong>{r.title}</strong>
                <div className="rec-status">
                  <span className="spinner" aria-hidden="true" />
                  מתמלל…
                </div>
              </div>
              <DeleteButton onDelete={() => handleDelete(r.id)} />
            </div>
          )
        }

        if (status === 'failed') {
          return (
            <div key={r.id} className="rec-row">
              <div className="rec-card rec-card--failed">
                <strong>{r.title}</strong>
                <div className="rec-status rec-status--error">{r.error || 'התמלול נכשל'}</div>
              </div>
              <DeleteButton onDelete={() => handleDelete(r.id)} />
            </div>
          )
        }

        return (
          <div key={r.id} className="rec-row">
            <button className="rec-card" onClick={() => onOpen(r)}>
              <strong>{r.title}</strong>
              <div className="save-state">{fmtTime(r.durationSec)}</div>
            </button>
            <DeleteButton onDelete={() => handleDelete(r.id)} />
          </div>
        )
      })}
    </div>
  )
}
