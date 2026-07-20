import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { Transcript } from '../types'
import { useEditor } from '../state/store'
import { bodySha256Hex } from '../api/sign'
import { ExportDialog } from './ExportDialog'

// jsdom doesn't implement <dialog> interactivity (showModal/close throw
// "not a function"). Stub them so the component's calls are no-ops, same
// as any other unsupported jsdom API.
beforeAll(() => {
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
  }
  if (!HTMLDialogElement.prototype.close) {
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
  }
})

function loadFixture(): void {
  const transcript: Transcript = {
    version: 1,
    speakers: { S0: 'דובר 1' },
    segments: [{ id: 'a', start: 0, end: 1, speaker: 'S0', text: 'שלום', confidence: 1 }],
  }
  useEditor.getState().load({ id: 'rec1', title: 't', durationSec: 4, audioUrl: '/x' }, transcript)
}

beforeEach(() => {
  loadFixture()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ExportDialog export POST', () => {
  it('attaches x-amz-content-sha256 equal to the hash of the sent body', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['%PDF-fake']),
    })
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:mock'), revokeObjectURL: vi.fn() })

    render(<ExportDialog recordingId="rec1" />)
    fireEvent.click(screen.getByRole('button', { name: 'ייצוא' }))
    fireEvent.click(screen.getByRole('button', { name: 'הורדה' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/recordings/rec1/export')
    expect(init.method).toBe('POST')

    const header = (init.headers as Record<string, string>)['x-amz-content-sha256']
    expect(header).toBeTruthy()
    expect(header).toBe(await bodySha256Hex(init.body as string))
  })
})
