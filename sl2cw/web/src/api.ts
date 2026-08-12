/**
 * Centralized API client with CSRF token management.
 *
 * Fetches the session token once on first use, then attaches it as
 * X-SL2CW-Token to all non-GET requests. For GET endpoints that require
 * CSRF (SSE streams, downloads), use getSessionToken() to append ?token= 
 * to the URL.
 */

let _token: string | null = null
let _tokenPromise: Promise<string> | null = null

/**
 * Returns the CSRF session token, fetching it on first call.
 * Use this to build URLs for EventSource or download links that need the token.
 */
export async function getSessionToken(): Promise<string> {
  if (_token) return _token
  if (_tokenPromise) return _tokenPromise

  _tokenPromise = fetch('/api/session-token')
    .then((res) => {
      if (!res.ok) throw new Error(`Failed to fetch session token: HTTP ${res.status}`)
      return res.json()
    })
    .then((data) => {
      _token = data.token
      _tokenPromise = null
      return _token!
    })
    .catch((err) => {
      _tokenPromise = null
      throw err
    })

  return _tokenPromise
}

/**
 * Wrapper around fetch that automatically attaches the CSRF token header.
 * All API calls should use this instead of raw fetch().
 */
export async function apiFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const token = await getSessionToken()
  const headers = new Headers(options.headers || {})
  headers.set('X-SL2CW-Token', token)
  return fetch(url, { ...options, headers })
}
