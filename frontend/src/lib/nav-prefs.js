export const PIN_LIMIT = 8
export const RECENT_LIMIT = 6
export const STORAGE_KEY = 'hertex.nav.prefs'

export const DEFAULT_PINS = [
  '/',
  '/crm/leads',
  '/sales/orders',
  '/finance/invoices',
  '/inventory/products',
]

export function normalizePath(path = '') {
  return String(path).split('?')[0].replace(/\/+$/, '') || '/'
}

export function emptyPrefs() {
  return { pinned: [], recent: [], customized: false }
}

function cleanPaths(value, limit) {
  if (!Array.isArray(value)) return []
  const seen = new Set()
  const result = []
  for (const entry of value) {
    if (typeof entry !== 'string') continue
    const path = normalizePath(entry)
    if (!path || seen.has(path)) continue
    seen.add(path)
    result.push(path)
    if (result.length >= limit) break
  }
  return result
}

export function sanitizePrefs(value) {
  if (!value || typeof value !== 'object') return emptyPrefs()
  return {
    pinned: cleanPaths(value.pinned, PIN_LIMIT),
    recent: cleanPaths(value.recent, RECENT_LIMIT),
    customized: value.customized === true,
  }
}

export function readPrefs(scope = 'default', storage = globalThis.localStorage) {
  try {
    const raw = storage?.getItem(STORAGE_KEY)
    if (!raw) return emptyPrefs()
    const parsed = JSON.parse(raw)
    return sanitizePrefs(parsed?.[scope] ?? parsed)
  } catch {
    return emptyPrefs()
  }
}

export function writePrefs(scope = 'default', prefs = emptyPrefs(), storage = globalThis.localStorage) {
  try {
    if (!storage) return
    const raw = storage.getItem(STORAGE_KEY)
    let root = {}
    if (raw) {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) root = parsed
    }
    root[scope] = sanitizePrefs(prefs)
    storage.setItem(STORAGE_KEY, JSON.stringify(root))
  } catch {
    /* storage unavailable or full: keep in-memory preferences */
  }
}

export function resolvePinned(prefs, availablePaths = []) {
  const allowed = availablePaths.length ? new Set(availablePaths.map(normalizePath)) : null
  const filter = (paths) => paths.filter((path) => !allowed || allowed.has(path))
  const source = prefs?.customized ? prefs.pinned ?? [] : DEFAULT_PINS
  return filter(source).slice(0, PIN_LIMIT)
}

export function rebuildPinned(prefs, availablePaths = []) {
  const allowed = new Set(availablePaths.map(normalizePath))
  return (prefs.pinned ?? []).filter((path) => allowed.has(path)).slice(0, PIN_LIMIT)
}

export function togglePinPaths(prefs, path, availablePaths = []) {
  const normalized = normalizePath(path)
  const current = resolvePinned(prefs, availablePaths)
  const isPinned = current.includes(normalized)
  if (!isPinned && current.length >= PIN_LIMIT) {
    return { prefs, error: `You can pin up to ${PIN_LIMIT} shortcuts. Unpin one first.` }
  }
  const pinned = isPinned
    ? current.filter((item) => item !== normalized)
    : [...current, normalized]
  return {
    prefs: {
      pinned,
      recent: cleanPaths(prefs?.recent, RECENT_LIMIT),
      customized: true,
    },
    pinned,
    isPinned,
  }
}

export function recordVisitPaths(prefs, path) {
  const normalized = normalizePath(path)
  if (!normalized) return prefs
  const previous = cleanPaths(prefs?.recent, RECENT_LIMIT).filter((item) => item !== normalized)
  return {
    ...sanitizePrefs(prefs),
    recent: [normalized, ...previous].slice(0, RECENT_LIMIT),
  }
}
