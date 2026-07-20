import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { RecordingList } from './RecordingList'
import type { RecordingMeta } from '../types'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function jsonResponse(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, statusText: '', json: async () => body }
}

const processingEntry: RecordingMeta = {
  id: 'abc123',
  title: 'my-clip',
  durationSec: 0,
  audioUrl: '/audio/local/abc123.m4a',
  status: 'processing',
}

/** Builds a fetch mock that plays out the full presign -> PUT -> transcribe
 * sequence for rid "abc123", and records every call (method + url) in order. */
function mockUploadFlow() {
  const calls: { method: string; url: string }[] = []
  let transcribed = false
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ method, url })
    if (url === '/api/recordings' && method === 'GET') {
      return jsonResponse(transcribed ? [processingEntry] : [])
    }
    if (url === '/api/recordings' && method === 'POST') {
      return jsonResponse({
        rid: 'abc123',
        uploadUrl: 'https://s3.example.com/upload',
        key: 'users/local/uploads/abc123.m4a',
      })
    }
    if (url === 'https://s3.example.com/upload' && method === 'PUT') {
      return { ok: true, status: 200 }
    }
    if (url === '/api/recordings/abc123/transcribe' && method === 'POST') {
      transcribed = true
      return jsonResponse(processingEntry)
    }
    throw new Error(`unexpected fetch: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

function pickFile(input: HTMLInputElement, file: File) {
  fireEvent.change(input, { target: { files: [file] } })
}

describe('RecordingList upload flow', () => {
  it('presigns, PUTs the bytes to S3, then starts transcription — in that order', async () => {
    const calls = mockUploadFlow()

    render(<RecordingList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByRole('button', { name: /הקלטה חדשה/ })).toBeTruthy())

    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    const file = new File(['bytes'], 'my-clip.m4a', { type: 'audio/mp4' })
    pickFile(input, file)

    await waitFor(() => expect(screen.getByText('מתמלל…')).toBeTruthy())

    const writes = calls.filter(
      (c) => c.url !== '/api/me' && !(c.url === '/api/recordings' && c.method === 'GET'),
    )
    expect(writes.map((c) => `${c.method} ${c.url}`)).toEqual([
      'POST /api/recordings',
      'PUT https://s3.example.com/upload',
      'POST /api/recordings/abc123/transcribe',
    ])
  })

  it('shows a quota alert and does not upload when presign returns 403', async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (url === '/api/recordings' && method === 'GET') return jsonResponse([])
      if (url === '/api/recordings' && method === 'POST') return jsonResponse({ error: 'quota' }, 403)
      throw new Error(`unexpected fetch: ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {})

    render(<RecordingList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByRole('button', { name: /הקלטה חדשה/ })).toBeTruthy())

    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    pickFile(input, new File(['bytes'], 'clip.m4a', { type: 'audio/mp4' }))

    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith('הגעת למכסה — יש למחוק הקלטה קיימת'),
    )
    // Never reached the S3 PUT or transcribe call.
    expect(fetchMock).not.toHaveBeenCalledWith(
      'https://s3.example.com/upload',
      expect.anything(),
    )
  })
})

describe('RecordingList row rendering', () => {
  it('renders a processing row as "מתמלל…", muted and not clickable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse([processingEntry])),
    )
    const onOpen = vi.fn()

    render(<RecordingList onOpen={onOpen} />)

    await waitFor(() => expect(screen.getByText('מתמלל…')).toBeTruthy())
    expect(screen.getByText('my-clip')).toBeTruthy()

    // The processing card is a <div>, not a <button> — clicking it must not open the recording.
    const card = screen.getByText('מתמלל…').closest('.rec-card')
    expect(card?.tagName).toBe('DIV')
    if (card) fireEvent.click(card)
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('renders a failed row with its error message and a delete control', async () => {
    const failedEntry: RecordingMeta = {
      id: 'bad1',
      title: 'oops',
      durationSec: 0,
      audioUrl: '/audio/local/bad1.m4a',
      status: 'failed',
      error: 'קובץ פגום',
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse([failedEntry])))

    render(<RecordingList onOpen={() => {}} />)

    await waitFor(() => expect(screen.getByText('קובץ פגום')).toBeTruthy())
    expect(screen.getByRole('button', { name: 'מחיקת ההקלטה' })).toBeTruthy()
  })

  it('renders a ready recording (no status) as a clickable card, same as today', async () => {
    const readyEntry: RecordingMeta = {
      id: 'r1',
      title: 'ready-one',
      durationSec: 65,
      audioUrl: '/audio/local/r1.m4a',
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse([readyEntry])))
    const onOpen = vi.fn()

    render(<RecordingList onOpen={onOpen} />)

    await waitFor(() => expect(screen.getByText('ready-one')).toBeTruthy())
    fireEvent.click(screen.getByText('ready-one'))
    expect(onOpen).toHaveBeenCalledWith(readyEntry)
  })

  it('deletes a recording after confirm and refreshes the list', async () => {
    const readyEntry: RecordingMeta = {
      id: 'r1',
      title: 'ready-one',
      durationSec: 65,
      audioUrl: '/audio/local/r1.m4a',
    }
    let deleted = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        if (url === '/api/recordings' && method === 'GET') {
          return jsonResponse(deleted ? [] : [readyEntry])
        }
        if (url === '/api/recordings/r1' && method === 'DELETE') {
          deleted = true
          return { ok: true, status: 204 }
        }
        throw new Error(`unexpected fetch: ${method} ${url}`)
      }),
    )
    vi.spyOn(window, 'confirm').mockReturnValue(true)

    render(<RecordingList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByText('ready-one')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: 'מחיקת ההקלטה' }))

    await waitFor(() => expect(screen.queryByText('ready-one')).toBeNull())
  })
})
