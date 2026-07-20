import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { UserBadge } from './UserBadge'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('UserBadge', () => {
  it('shows "מחובר: <user>" once /api/me resolves', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ user: 'owner' }) }),
    )

    render(<UserBadge />)

    await waitFor(() => expect(screen.getByText('מחובר: owner')).toBeTruthy())
  })

  it('hides the "מחובר" text but keeps the logout button if /api/me fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401, statusText: 'Unauthorized' }))

    render(<UserBadge />)

    // Logout must always be reachable, even when we don't know the user.
    await waitFor(() => expect(screen.getByRole('button', { name: 'התנתקות' })).toBeTruthy())
    expect(screen.queryByText(/מחובר:/)).toBeNull()
  })

  it('logout button evicts the cached Basic Auth credential and reloads', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ user: 'owner' }) }),
    )
    const openSpy = vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(() => {})
    const sendSpy = vi.spyOn(XMLHttpRequest.prototype, 'send').mockImplementation(() => {})

    // jsdom's window.location.reload can't be spied on directly (non-configurable),
    // so swap the whole location object for the duration of this test.
    const originalLocation = window.location
    const reloadSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, reload: reloadSpy },
    })

    try {
      render(<UserBadge />)
      await waitFor(() => expect(screen.getByText('מחובר: owner')).toBeTruthy())

      fireEvent.click(screen.getByRole('button', { name: 'התנתקות' }))

      expect(openSpy).toHaveBeenCalledWith('GET', '/api/me', false, 'logout', 'logout')
      expect(sendSpy).toHaveBeenCalled()
      expect(reloadSpy).toHaveBeenCalled()
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
    }
  })
})
