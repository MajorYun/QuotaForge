const match = location.hash.match(/^#qf=([0-9a-f]{64})$/)
if (match) {
  sessionStorage.setItem('qf.desktop', match[1])
  history.replaceState(null, '', location.pathname)
}
const session = sessionStorage.getItem('qf.desktop')
export const isDesktopSession = !!session
if (session) {
  const original = window.fetch.bind(window)
  window.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), location.href)
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) return original(input, init)
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined))
    headers.set('X-QF-Desktop', session)
    return original(input, { ...init, headers, redirect: 'error' })
  }
}
export function localSocket(url: string) {
  const dest = new URL(url, location.href)
  if (!session) return new WebSocket(url)
  if (dest.host !== location.host || dest.protocol !== 'ws:') throw new Error('Invalid local socket')
  return new WebSocket(url, ['qf.v1', 'qf.' + session])
}
