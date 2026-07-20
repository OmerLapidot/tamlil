import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Transcript } from '../types'
import { bodySha256Hex } from './sign'
import { api } from './client'

describe('bodySha256Hex', () => {
  it('matches the known SHA-256 of the empty string', async () => {
    expect(await bodySha256Hex('')).toBe(
      'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    )
  })

  it('matches the known SHA-256 of a small JSON string', async () => {
    // node -e "console.log(require('crypto').createHash('sha256').update('{\"a\":1}').digest('hex'))"
    expect(await bodySha256Hex('{"a":1}')).toBe(
      '015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862',
    )
  })

  it('is lowercase hex, 64 chars', async () => {
    const hex = await bodySha256Hex('hello world')
    expect(hex).toMatch(/^[0-9a-f]{64}$/)
  })
})

describe('putTranscript signs the exact sent body', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('attaches x-amz-content-sha256 equal to the hash of the sent body', async () => {
    const tr: Transcript = {
      version: 1,
      speakers: { S0: 'דובר 1' },
      segments: [{ id: 'a', start: 0, end: 1, speaker: 'S0', text: 'שלום', confidence: 1 }],
    }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ version: 2 }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await api.putTranscript('rec1', tr)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/recordings/rec1/transcript')
    expect(init.method).toBe('PUT')
    expect(init.body).toBe(JSON.stringify(tr))

    const header = (init.headers as Record<string, string>)['x-amz-content-sha256']
    expect(header).toBeTruthy()
    expect(header).toBe(await bodySha256Hex(init.body as string))
  })
})
