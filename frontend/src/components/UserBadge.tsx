import { useEffect, useState } from 'react'
import { api } from '../api/client'

/**
 * Best-effort Basic Auth "logout". The browser caches the Basic Auth
 * credential for the realm and there's no real logout endpoint — the classic
 * trick is to fire a synchronous request with bogus inline credentials,
 * which makes Chrome/Firefox overwrite the cached credential, then reload so
 * the next request re-prompts. Safari may keep the old credential until the
 * tab is closed; the button's tooltip says so.
 */
export function logoutBasicAuth() {
  try {
    const xhr = new XMLHttpRequest()
    xhr.open('GET', '/api/me', false, 'logout', 'logout') // sync, bogus user:pass
    xhr.send()
  } catch {
    /* ignore — reload still forces a fresh prompt on most browsers */
  }
  window.location.reload()
}

/** Subtle "מחובר: <user>" line with a best-effort logout button. Fetches /api/me once; shows nothing on error. */
export function UserBadge() {
  const [user, setUser] = useState('')
  useEffect(() => {
    api
      .getMe()
      .then((r) => setUser(r.user))
      .catch(() => {})
  }, [])
  // The logout button always renders (even if /api/me failed) — a logout
  // control that hides when your session is broken is backwards. The
  // "מחובר: <user>" text is shown only once we know who you are.
  return (
    <p className="user-badge">
      {user ? `מחובר: ${user}` : ''}
      <button
        type="button"
        className="logout-btn"
        onClick={logoutBasicAuth}
        title="אם עדיין מחובר/ת, סגור/סגרי את הכרטיסייה"
      >
        התנתקות
      </button>
    </p>
  )
}
