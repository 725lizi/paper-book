const KEY = 'paper-book-m4-session-id'


export function getM4SessionId() {
  try {
    const existing = window.localStorage.getItem(KEY)
    if (existing) return existing
    const value = window.crypto?.randomUUID
      ? window.crypto.randomUUID()
      : `session-${Date.now()}-${Math.random().toString(16).slice(2)}`
    window.localStorage.setItem(KEY, value)
    return value
  } catch {
    return `session-${Date.now()}`
  }
}
