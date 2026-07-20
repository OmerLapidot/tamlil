import type { RecordingMeta, Transcript } from '../types'
import { bodySha256Hex } from './sign'

export class ConflictError extends Error {}
export class QuotaError extends Error {}

async function json<T>(res: Response): Promise<T> {
  if (res.status === 409) throw new ConflictError()
  if (res.status === 403) throw new QuotaError()
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return res.json()
}

export const api = {
  listRecordings: () => fetch('/api/recordings').then((r) => json<RecordingMeta[]>(r)),
  getTranscript: (rid: string) =>
    fetch(`/api/recordings/${rid}/transcript`).then((r) => json<Transcript>(r)),
  putTranscript: async (rid: string, tr: Transcript) => {
    const body = JSON.stringify(tr)
    return fetch(`/api/recordings/${rid}/transcript`, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        'x-amz-content-sha256': await bodySha256Hex(body),
      },
      body,
    }).then((r) => json<{ version: number }>(r))
  },
  exportUrl: (rid: string) => `/api/recordings/${rid}/export`,
  getMe: () => fetch('/api/me').then((r) => json<{ user: string }>(r)),

  // Upload flow (sub-project 2 / Phase A): presign -> PUT bytes to S3 -> start transcription.
  presignUpload: async (payload: { filename: string; contentType: string }) => {
    const body = JSON.stringify(payload)
    return fetch('/api/recordings', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'x-amz-content-sha256': await bodySha256Hex(body),
      },
      body,
    }).then((r) => json<{ rid: string; uploadUrl: string | null; key: string }>(r))
  },
  // Direct cross-origin PUT of the file bytes to the presigned S3 URL. Deliberately
  // bypasses json()/bodySha256Hex — this is NOT a request to our app's Lambda (no
  // SigV4 body-hash header, no Basic Auth), just a plain PUT straight to S3.
  uploadToS3: (uploadUrl: string, file: File) =>
    fetch(uploadUrl, {
      method: 'PUT',
      body: file,
      headers: { 'content-type': file.type || 'application/octet-stream' },
    }),
  startTranscribe: async (rid: string, filename: string) => {
    const body = JSON.stringify({ filename })
    return fetch(`/api/recordings/${rid}/transcribe`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'x-amz-content-sha256': await bodySha256Hex(body),
      },
      body,
    }).then((r) => json<RecordingMeta>(r))
  },
  deleteRecording: (rid: string) =>
    fetch(`/api/recordings/${rid}`, { method: 'DELETE' }).then((r) => {
      if (r.status === 403) throw new QuotaError()
      if (!r.ok && r.status !== 204) throw new Error(`${r.status} ${r.statusText}`)
    }),
}
