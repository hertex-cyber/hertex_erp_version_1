import { useMemo } from 'react'
import { create } from 'zustand'
import {
  emptyPrefs,
  normalizePath,
  readPrefs,
  recordVisitPaths,
  rebuildPinned,
  resolvePinned,
  togglePinPaths,
  writePrefs,
} from '../lib/nav-prefs'
import { allNavItems, canNavigate } from '../lib/nav'

export const useNavPrefs = create((set, get) => ({
  scope: 'default',
  prefs: emptyPrefs(),

  setScope: (scope) => {
    const key = scope || 'default'
    if (get().scope === key) return
    set({ scope: key, prefs: readPrefs(key) })
  },

  togglePin: (path, allowedPaths = []) => {
    const { prefs, scope } = get()
    const result = togglePinPaths(prefs, normalizePath(path), allowedPaths)
    if (result.error) return result
    writePrefs(scope, result.prefs)
    set({ prefs: result.prefs })
    return result
  },

  recordVisit: (path) => {
    const { prefs, scope } = get()
    const next = recordVisitPaths(prefs, path)
    if (next.recent.join('|') === (prefs.recent ?? []).join('|')) return
    writePrefs(scope, next)
    set({ prefs: next })
  },

  syncAccess: (allowedPaths = []) => {
    const { prefs, scope } = get()
    if (!prefs.customized) return
    const pinned = rebuildPinned(prefs, allowedPaths)
    if (pinned.join('|') === (prefs.pinned ?? []).join('|')) return
    const next = { ...prefs, pinned }
    writePrefs(scope, next)
    set({ prefs: next })
  },
}))

export function useNavPrefsState(auth) {
  const prefs = useNavPrefs((state) => state.prefs)
  const togglePin = useNavPrefs((state) => state.togglePin)
  const recordVisit = useNavPrefs((state) => state.recordVisit)

  const allowedPaths = useMemo(
    () => allNavItems().filter((item) => canNavigate(item, auth)).map((item) => item.to),
    [auth],
  )
  const itemsByPath = useMemo(
    () => new Map(allNavItems().map((item) => [item.to, item])),
    [],
  )
  const pinnedPaths = useMemo(() => resolvePinned(prefs, allowedPaths), [prefs, allowedPaths])
  const recentPaths = useMemo(
    () => (prefs.recent ?? []).filter((path) => allowedPaths.includes(path)),
    [prefs, allowedPaths],
  )

  return {
    pinnedPaths,
    recentPaths,
    itemsByPath,
    allowedPaths,
    togglePin: (path) => togglePin(path, allowedPaths),
    recordVisit,
  }
}
