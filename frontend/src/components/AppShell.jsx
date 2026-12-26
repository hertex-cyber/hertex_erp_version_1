import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import {
  Bell,
  ChevronDown,
  ChevronRight,
  Command,
  LogOut,
  Menu,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Search,
  Shield,
  Sparkles,
  X,
  Zap,
} from 'lucide-react'
import BrandLogo from './BrandLogo'
import { cn } from '../lib/format'
import {
  NAV_GROUPS,
  PRIMARY_DOMAIN_KEYS,
  allNavItems,
  canNavigate,
  domainByKey,
  domainForPath,
  domainLandingPath,
  filterNavDomains,
  filterNavGroups,
  navLabel,
} from '../lib/nav'
import { normalizePath } from '../lib/nav-prefs'
import { useAuth } from '../store/auth'
import { useNavPrefs, useNavPrefsState } from '../store/navPrefs'
import { toast } from '../store/toast'
import { Avatar, Modal } from './ui'

function Brand({ compact = false }) {
  return (
    <Link to="/" className={cn('flex items-center gap-3', compact && 'justify-center')}>
      <BrandLogo compact={compact} className="drop-shadow-[0_6px_18px_rgba(255,105,0,0.35)]" />
      {!compact && (
        <span className="min-w-0">
          <span className="display block truncate text-lg font-semibold leading-none text-white">Hertex</span>
          <span className="mt-1 block text-[9px] font-bold uppercase tracking-[0.28em] text-white/40">Enterprise suite</span>
        </span>
      )}
    </Link>
  )
}

function PinButton({ pinned, label, onToggle, className }) {
  return (
    <button
      type="button"
      onClick={(event) => {
        event.preventDefault()
        event.stopPropagation()
        onToggle()
      }}
      aria-label={pinned ? `Unpin ${label}` : `Pin ${label}`}
      aria-pressed={pinned}
      title={pinned ? `Unpin ${label}` : `Pin ${label} to quick access`}
      className={cn(
        'inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-lg transition',
        pinned
          ? 'text-gold hover:bg-gold/15'
          : 'text-white/35 opacity-0 hover:bg-white/10 hover:text-white focus-visible:opacity-100 group-hover/row:opacity-100',
        className,
      )}
    >
      <Pin size={12} strokeWidth={2} className={pinned ? 'fill-current' : ''} />
    </button>
  )
}

function NavRow({ item, label, collapsed, pinned, onTogglePin, onNavigate, showGroup = false, pinPosition = 'absolute' }) {
  const Icon = item.icon
  return (
    <div className="group/row relative flex items-center">
      <NavLink
        to={item.to}
        end={item.end}
        title={collapsed ? label : undefined}
        onClick={onNavigate}
        className={({ isActive }) =>
          cn(
            'relative flex min-w-0 flex-1 items-center gap-3 rounded-xl px-2.5 py-2 text-[13px] font-medium transition',
            collapsed ? 'justify-center px-0 py-2.5' : pinned ? 'pr-9' : 'pr-3',
            isActive
              ? 'bg-white/[0.11] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.06)] before:absolute before:left-0 before:top-1/2 before:h-5 before:w-[3px] before:-translate-y-1/2 before:rounded-full before:bg-gold'
              : 'text-white/55 hover:bg-white/[0.06] hover:text-white/90',
          )
        }
      >
        {({ isActive }) => (
          <>
            <Icon size={17} strokeWidth={isActive ? 2.2 : 1.8} className={cn('shrink-0', isActive ? 'text-gold' : 'text-white/45 group-hover/row:text-white/75')} />
            {!collapsed && (
              <span className="min-w-0 flex-1 truncate">
                <span className="block truncate">{label}</span>
                {showGroup && <span className="block truncate text-[10px] text-white/30">{item.group}</span>}
              </span>
            )}
          </>
        )}
      </NavLink>
      {!collapsed && (
        <PinButton
          pinned={pinned}
          label={label}
          onToggle={() => onTogglePin(item.to)}
          className={pinPosition === 'static' ? 'ml-1 opacity-100' : 'absolute right-1.5 top-1/2 -translate-y-1/2'}
        />
      )}
    </div>
  )
}

function SidebarContent({ collapsed, onNavigate, onCollapse, activeDomainKey }) {
  const auth = useAuth()
  const location = useLocation()
  const [query, setQuery] = useState('')
  const [hasMore, setHasMore] = useState(false)
  const navRef = useRef(null)
  const navPrefs = useNavPrefsState(auth)
  const domains = useMemo(() => filterNavDomains(auth), [auth])
  const domain = domains.find((entry) => entry.key === activeDomainKey)
    ?? domains.find((entry) => entry.key === domainForPath(location.pathname))
    ?? domains[0]
  const currentPath = normalizePath(location.pathname)

  const [expanded, setExpanded] = useState({})
  useEffect(() => {
    const match = domain?.sections.find((section) => section.items.some((item) => normalizePath(item.to) === currentPath))
    const initial = match?.key ?? domain?.sections?.[0]?.key
    setExpanded(initial ? { [initial]: true } : {})
  }, [domain?.key, currentPath])

  const visibleGroups = useMemo(() => filterNavGroups(NAV_GROUPS, auth), [auth])
  const matches = useMemo(() => {
    if (!query.trim()) return []
    const needle = query.toLowerCase()
    return visibleGroups
      .flatMap((group) => group.items.map((item) => ({ ...item, group: group.label })))
      .filter((item) => navLabel(item, auth).toLowerCase().includes(needle) || item.group.toLowerCase().includes(needle))
      .slice(0, 30)
  }, [auth, query, visibleGroups])

  const pinnedItems = navPrefs.pinnedPaths.map((path) => navPrefs.itemsByPath.get(path)).filter(Boolean)
  const currentItem = navPrefs.itemsByPath.get(currentPath)
  const currentPinned = navPrefs.pinnedPaths.includes(currentPath)

  const togglePin = (path) => {
    const result = navPrefs.togglePin(path)
    if (result.error) toast.info('Pin limit reached', result.error)
  }

  const updateScrollHint = useCallback(() => {
    const el = navRef.current
    if (el) setHasMore(el.scrollTop + el.clientHeight < el.scrollHeight - 8)
  }, [])

  useEffect(() => {
    updateScrollHint()
    window.addEventListener('resize', updateScrollHint)
    return () => window.removeEventListener('resize', updateScrollHint)
  }, [domain, collapsed, query, expanded, updateScrollHint])

  return (
    <div className="flex h-full flex-col">
      <div className={cn('flex h-[74px] items-center border-b border-white/10 px-5', collapsed ? 'justify-center px-2' : 'justify-between')}>
        <Brand compact={collapsed} />
        {!collapsed && (
          <button
            type="button"
            onClick={onCollapse}
            className="hidden rounded-lg p-1.5 text-white/40 transition hover:bg-white/10 hover:text-white lg:inline-flex"
            aria-label="Collapse sidebar"
          >
            <PanelLeftClose size={16} />
          </button>
        )}
      </div>

      {!collapsed && (
        <div className="px-4 pt-4">
          <div className="relative">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-white/35" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Find a module…"
              className="w-full rounded-xl border border-white/10 bg-white/[0.06] py-2 pl-9 pr-3 text-xs text-white outline-none transition placeholder:text-white/30 focus:border-gold/40 focus:bg-white/[0.09]"
            />
          </div>
        </div>
      )}

      <div className="relative flex-1 overflow-hidden">
        <nav ref={navRef} onScroll={updateScrollHint} className="nav-scroll h-full overflow-y-auto px-3 py-4">
          {query.trim() ? (
            <div>
              <p className="mb-2 px-2.5 text-[9px] font-bold uppercase tracking-[0.22em] text-white/30">
                Matches ({matches.length})
              </p>
              <div className="space-y-0.5">
                {matches.map((item) => (
                  <NavRow
                    key={item.to}
                    item={item}
                    label={navLabel(item, auth)}
                    collapsed={collapsed}
                    pinned={navPrefs.pinnedPaths.includes(normalizePath(item.to))}
                    onTogglePin={togglePin}
                    onNavigate={() => { setQuery(''); onNavigate?.() }}
                    showGroup
                  />
                ))}
              </div>
              {!matches.length && <p className="px-3 py-4 text-xs text-white/40">No modules match “{query}”.</p>}
            </div>
          ) : (
            <>
              {pinnedItems.length > 0 && (
                <div className="mb-5">
                  {!collapsed && (
                    <div className="mb-2 flex items-center justify-between px-2.5">
                      <p className="flex items-center gap-1.5 text-[9px] font-bold uppercase tracking-[0.22em] text-gold/80">
                        <Pin size={10} className="fill-current" /> Pinned
                      </p>
                      {currentItem && (
                        <button
                          type="button"
                          onClick={() => togglePin(currentPath)}
                          title={currentPinned ? 'Unpin this page' : 'Pin this page'}
                          aria-label={currentPinned ? 'Unpin this page' : 'Pin this page'}
                          className={cn(
                            'rounded-md p-1 transition hover:bg-white/10',
                            currentPinned ? 'text-gold' : 'text-white/35 hover:text-white',
                          )}
                        >
                          <Pin size={11} className={currentPinned ? 'fill-current' : ''} />
                        </button>
                      )}
                    </div>
                  )}
                  <div className="space-y-0.5">
                    {pinnedItems.map((item) => (
                      <NavRow
                        key={`pin-${item.to}`}
                        item={item}
                        label={navLabel(item, auth)}
                        collapsed={collapsed}
                        pinned
                        onTogglePin={togglePin}
                        onNavigate={onNavigate}
                      />
                    ))}
                  </div>
                </div>
              )}

              {!collapsed && domain && (
                <div className="mb-3 flex items-center justify-between px-2.5">
                  <p className="text-[9px] font-bold uppercase tracking-[0.22em] text-white/30">{domain.label}</p>
                  <span className="text-[10px] text-white/25">{domain.count} pages</span>
                </div>
              )}

              {collapsed && <div className="mx-2 mb-3 h-px bg-white/10" />}

              {domain?.sections.map((section) => {
                const isOpen = collapsed || Boolean(expanded[section.key])
                return (
                  <div key={section.key} className="mb-3">
                    {!collapsed && section.label && (
                      <button
                        type="button"
                        onClick={() => setExpanded((state) => ({ ...state, [section.key]: !state[section.key] }))}
                        aria-expanded={isOpen}
                        className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[11px] font-semibold text-white/45 transition hover:bg-white/[0.04] hover:text-white/80"
                      >
                        {isOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                        <span className="min-w-0 flex-1 truncate">{section.label}</span>
                        <span className="text-[10px] font-medium text-white/25">{section.items.length}</span>
                      </button>
                    )}
                    {isOpen && (
                      <div className={cn('space-y-0.5', !collapsed && section.label && 'mt-1 pl-2')}>
                        {section.items.map((item) => (
                          <NavRow
                            key={item.to}
                            item={item}
                            label={navLabel(item, auth)}
                            collapsed={collapsed}
                            pinned={navPrefs.pinnedPaths.includes(normalizePath(item.to))}
                            onTogglePin={togglePin}
                            onNavigate={onNavigate}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
              {!domain && <p className="px-3 text-xs text-white/40">No modules available for your role.</p>}

              {!collapsed && visibleGroups.length > 1 && (
                <p className="mt-4 px-2.5 text-[10px] leading-relaxed text-white/25">
                  Switch domains in the top tabs · hover any page to pin it
                </p>
              )}
            </>
          )}
        </nav>
        {hasMore && !collapsed && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0 flex h-12 items-end justify-center bg-gradient-to-t from-[#020203] via-[#020203]/80 to-transparent pb-1">
            <ChevronDown size={14} className="text-white/50" />
          </div>
        )}
      </div>

      <div className={cn('border-t border-white/10 p-3', collapsed && 'px-2')}>
        <MiniProfile collapsed={collapsed} />
      </div>
    </div>
  )
}

function MiniProfile({ collapsed }) {
  const { user, roles, logout } = useAuth()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)

  const signOut = async () => {
    await logout()
    navigate('/login', { replace: true })
  }

  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className={cn(
          'flex w-full items-center gap-2.5 rounded-xl p-1.5 text-left transition hover:bg-white/[0.07]',
          collapsed && 'justify-center',
        )}
      >
        <Avatar name={user?.full_name} size="sm" className="bg-gold/20 text-gold ring-gold/20" />
        {!collapsed && (
          <span className="min-w-0 flex-1">
            <span className="block truncate text-xs font-semibold text-white">{user?.full_name ?? 'Hertex user'}</span>
            <span className="block truncate text-[10px] capitalize text-white/40">{(roles[0] ?? 'member').replaceAll('_', ' ')}</span>
          </span>
        )}
        {!collapsed && <ChevronDown size={14} className="text-white/35" />}
      </button>
      {open && (
        <div className="absolute bottom-full left-0 z-40 mb-2 w-56 overflow-hidden rounded-xl border border-line bg-surface p-1.5 shadow-[var(--shadow-float)]">
          <div className="border-b border-line px-3 py-2">
            <p className="truncate text-xs font-bold text-ink">{user?.email}</p>
            <p className="mt-0.5 text-[10px] text-muted">Signed in to Hertex ERP</p>
          </div>
          <button
            type="button"
            className="mt-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink"
            onClick={() => { setOpen(false); navigate('/settings/security') }}
          >
            <Shield size={14} /> Security settings
          </button>
          <button type="button" className="mt-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold text-rose-600 transition hover:bg-rose-50" onClick={signOut}>
            <LogOut size={14} /> Sign out
          </button>
        </div>
      )}
    </div>
  )
}

function DomainTabs({ domains, activeKey, onSelect }) {
  const auth = useAuth()
  const navigate = useNavigate()
  const [moreOpen, setMoreOpen] = useState(false)
  const [menuPos, setMenuPos] = useState(null)
  const moreRef = useRef(null)
  const panelRef = useRef(null)
  const primary = PRIMARY_DOMAIN_KEYS.map((key) => domains.find((domain) => domain.key === key)).filter(Boolean)
  const overflow = domains.filter((domain) => !PRIMARY_DOMAIN_KEYS.includes(domain.key))

  const positionMenu = useCallback(() => {
    const rect = moreRef.current?.getBoundingClientRect()
    if (!rect) return
    setMenuPos({
      top: rect.bottom + 8,
      left: Math.max(12, Math.min(rect.left, window.innerWidth - 240)),
    })
  }, [])

  useLayoutEffect(() => {
    if (moreOpen) positionMenu()
  }, [moreOpen, positionMenu])

  useEffect(() => {
    if (!moreOpen) return undefined
    const onDown = (event) => {
      if (!moreRef.current?.contains(event.target) && !panelRef.current?.contains(event.target)) {
        setMoreOpen(false)
      }
    }
    const onKey = (event) => { if (event.key === 'Escape') setMoreOpen(false) }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('resize', positionMenu)
    window.addEventListener('scroll', positionMenu, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', positionMenu)
      window.removeEventListener('scroll', positionMenu, true)
    }
  }, [moreOpen, positionMenu])

  const select = (domain) => {
    const target = domainLandingPath(domain, auth)
    if (target) navigate(target)
    onSelect(domain.key)
    setMoreOpen(false)
  }

  return (
    <div className="flex h-11 items-center gap-2 border-t border-line/60">
      <nav className="nav-tabs flex min-w-0 flex-1 items-center gap-1 overflow-x-auto" aria-label="Module domains">
        {primary.map((domain) => {
          const Icon = domain.icon
          const active = domain.key === activeKey
          return (
            <button
              key={domain.key}
              type="button"
              onClick={() => select(domain)}
              aria-current={active ? 'page' : undefined}
              className={cn(
                'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-xs font-semibold transition',
                active
                  ? 'bg-primary/12 text-ink ring-1 ring-inset ring-primary/35'
                  : 'text-muted hover:bg-surface-2 hover:text-ink',
              )}
            >
              <Icon size={14} className={active ? 'text-gold' : 'text-muted'} />
              <span>{domain.tabLabel}</span>
            </button>
          )
        })}
        {overflow.length > 0 && (
          <div ref={moreRef} className="shrink-0">
            <button
              type="button"
              onClick={() => setMoreOpen((value) => !value)}
              aria-expanded={moreOpen}
              className={cn(
                'inline-flex h-8 items-center gap-1 rounded-lg px-2.5 text-xs font-semibold transition',
                overflow.some((domain) => domain.key === activeKey)
                  ? 'bg-primary/12 text-ink ring-1 ring-inset ring-primary/35'
                  : 'text-muted hover:bg-surface-2 hover:text-ink',
              )}
            >
              <MoreHorizontal size={15} />
              <span>More</span>
              <ChevronDown size={11} />
            </button>
          </div>
        )}
      </nav>

      {moreOpen && menuPos && createPortal(
        <div
          ref={panelRef}
          style={{ top: menuPos.top, left: menuPos.left }}
          className="fixed z-50 w-56 rounded-xl border border-line bg-surface p-1.5 shadow-[var(--shadow-float)] animate-in"
        >
          <p className="px-2.5 py-1.5 text-[9px] font-bold uppercase tracking-[0.2em] text-muted">More domains</p>
          {overflow.map((domain) => {
            const Icon = domain.icon
            return (
              <button
                key={domain.key}
                type="button"
                onClick={() => select(domain)}
                className={cn(
                  'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-semibold transition',
                  domain.key === activeKey ? 'bg-primary/10 text-ink' : 'text-ink-soft hover:bg-surface-2 hover:text-ink',
                )}
              >
                <Icon size={15} className="text-muted" />
                <span className="flex-1 truncate">{domain.label}</span>
                <span className="text-[10px] font-medium text-muted">{domain.count}</span>
              </button>
            )
          })}
        </div>,
        document.body,
      )}
    </div>
  )
}

function QuickMenu({ open, onClose, onOpenPalette }) {
  const auth = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [query, setQuery] = useState('')
  const navPrefs = useNavPrefsState(auth)
  const currentPath = normalizePath(location.pathname)

  useEffect(() => {
    if (open) setQuery('')
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const onKey = (event) => { if (event.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  const togglePin = (path) => {
    const result = navPrefs.togglePin(path)
    if (result.error) toast.info('Pin limit reached', result.error)
  }

  const results = query.trim()
    ? allNavItems()
        .filter((item) => canNavigate(item, auth))
        .filter((item) => navLabel(item, auth).toLowerCase().includes(query.toLowerCase()) || item.group.toLowerCase().includes(query.toLowerCase()))
        .slice(0, 8)
    : []

  const pinned = navPrefs.pinnedPaths.map((path) => navPrefs.itemsByPath.get(path)).filter(Boolean)
  const recent = navPrefs.recentPaths
    .filter((path) => !navPrefs.pinnedPaths.includes(path))
    .map((path) => navPrefs.itemsByPath.get(path))
    .filter(Boolean)

  const go = (to) => {
    navigate(to)
    onClose()
  }

  return (
    <div className="absolute right-4 top-full z-50 mt-1 w-[320px] max-w-[calc(100vw-2rem)] rounded-2xl border border-line bg-surface p-3 shadow-[var(--shadow-float)] animate-in lg:right-8">
      <div className="mb-2 flex items-center justify-between px-1">
        <p className="flex items-center gap-1.5 text-xs font-bold text-ink"><Zap size={13} className="text-gold" /> Quick menu</p>
        {navPrefs.itemsByPath.has(currentPath) && (
          <button
            type="button"
            onClick={() => togglePin(currentPath)}
            className={cn(
              'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold transition hover:bg-surface-2',
              navPrefs.pinnedPaths.includes(currentPath) ? 'text-gold' : 'text-muted hover:text-ink',
            )}
          >
            <Pin size={11} className={navPrefs.pinnedPaths.includes(currentPath) ? 'fill-current' : ''} />
            {navPrefs.pinnedPaths.includes(currentPath) ? 'Unpin page' : 'Pin page'}
          </button>
        )}
      </div>

      <div className="relative mb-3">
        <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
        <input
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Jump to any page…"
          className="w-full rounded-xl border border-line bg-canvas py-2 pl-8 pr-3 text-xs text-ink outline-none transition placeholder:text-muted focus:border-primary/40"
        />
      </div>

      {query.trim() ? (
        <div className="space-y-0.5">
          {results.map((item) => (
            <div key={item.to} className="group/row flex items-center">
              <button
                type="button"
                onClick={() => go(item.to)}
                className="flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink"
              >
                <item.icon size={15} className="text-muted" />
                <span className="min-w-0 flex-1 truncate">{navLabel(item, auth)}</span>
                <span className="truncate text-[10px] font-normal text-muted">{item.group}</span>
              </button>
              <PinButton
                pinned={navPrefs.pinnedPaths.includes(normalizePath(item.to))}
                label={navLabel(item, auth)}
                onToggle={() => togglePin(item.to)}
                className="mr-1"
              />
            </div>
          ))}
          {!results.length && <p className="px-3 py-5 text-center text-xs text-muted">No matching pages.</p>}
        </div>
      ) : (
        <div className="space-y-3">
          <div>
            <p className="mb-1 px-2 text-[9px] font-bold uppercase tracking-[0.2em] text-muted">Pinned shortcuts</p>
            <div className="space-y-0.5">
              {pinned.map((item) => (
                <div key={item.to} className="group/row flex items-center">
                  <button
                    type="button"
                    onClick={() => go(item.to)}
                    className="flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink"
                  >
                    <item.icon size={15} className="text-gold" />
                    <span className="truncate">{navLabel(item, auth)}</span>
                  </button>
                  <PinButton pinned label={navLabel(item, auth)} onToggle={() => togglePin(item.to)} className="mr-1" />
                </div>
              ))}
            </div>
          </div>
          {recent.length > 0 && (
            <div>
              <p className="mb-1 px-2 text-[9px] font-bold uppercase tracking-[0.2em] text-muted">Recently visited</p>
              <div className="space-y-0.5">
                {recent.map((item) => (
                  <div key={item.to} className="group/row flex items-center">
                    <button
                      type="button"
                      onClick={() => go(item.to)}
                      className="flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink"
                    >
                      <item.icon size={15} className="text-muted" />
                      <span className="truncate">{navLabel(item, auth)}</span>
                    </button>
                    <PinButton
                      pinned={false}
                      label={navLabel(item, auth)}
                      onToggle={() => togglePin(item.to)}
                      className="mr-1"
                    />
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        onClick={() => { onClose(); onOpenPalette() }}
        className="mt-3 flex w-full items-center justify-between rounded-xl border border-line bg-canvas px-3 py-2 text-[11px] font-semibold text-muted transition hover:text-ink"
      >
        <span>Browse all {NAV_GROUPS.length} module groups</span>
        <span className="inline-flex items-center gap-0.5 rounded border border-line px-1.5 py-0.5 text-[9px]">
          <Command size={9} /> K
        </span>
      </button>
    </div>
  )
}

function CommandPalette({ open, onClose }) {
  const auth = useAuth()
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const navPrefs = useNavPrefsState(auth)

  const items = useMemo(() => {
    const all = allNavItems().filter((item) => canNavigate(item, auth))
    if (!query.trim()) {
      const pinned = navPrefs.pinnedPaths.map((path) => all.find((item) => normalizePath(item.to) === path)).filter(Boolean)
      return [...pinned, ...all.filter((item) => !pinned.some((entry) => entry.to === item.to))].slice(0, 10)
    }
    const needle = query.toLowerCase()
    return all.filter((item) => navLabel(item, auth).toLowerCase().includes(needle) || item.group.toLowerCase().includes(needle)).slice(0, 10)
  }, [auth, query, navPrefs.pinnedPaths])

  useEffect(() => {
    if (open) setQuery('')
  }, [open])

  const togglePin = (path) => {
    const result = navPrefs.togglePin(path)
    if (result.error) toast.info('Pin limit reached', result.error)
  }

  return (
    <Modal open={open} onClose={onClose} title="Jump to…" description="Search modules and pages. Press Enter to open the first result." size="sm">
      <input
        autoFocus
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && items[0]) {
            navigate(items[0].to)
            onClose()
          }
        }}
        className="input"
        placeholder="Type a module name…"
      />
      <div className="mt-3 space-y-1">
        {items.map((item) => {
          const Icon = item.icon
          const pinned = navPrefs.pinnedPaths.includes(normalizePath(item.to))
          return (
            <div key={item.to} className="group/row flex items-center">
              <button
                type="button"
                onClick={() => {
                  navigate(item.to)
                  onClose()
                }}
                className="flex min-w-0 flex-1 items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium text-ink-soft transition hover:bg-surface-2 hover:text-ink"
              >
                <Icon size={16} className={pinned ? 'text-gold' : 'text-muted'} />
                <span className="min-w-0 flex-1 truncate">{navLabel(item, auth)}</span>
                <span className="text-[10px] font-normal text-muted">{item.group}</span>
              </button>
              <PinButton pinned={pinned} label={navLabel(item, auth)} onToggle={() => togglePin(item.to)} className="mr-2" />
            </div>
          )
        })}
        {!items.length && <p className="px-3 py-6 text-center text-xs text-muted">No modules found.</p>}
      </div>
    </Modal>
  )
}

const FOOTER_QUICK_LINKS = [
  { label: 'Command centre', to: '/' },
  { label: 'AI calling', to: '/ai-calling' },
  { label: 'Settings', to: '/settings' },
  { label: 'Security', to: '/settings/security' },
  { label: 'Support', to: '/support' },
]

function ProductFooter() {
  return (
    <footer className="sticky bottom-0 z-20 border-t border-line/70 bg-surface/80 backdrop-blur-xl">
      <div className="flex h-10 w-full items-center gap-3 px-4 sm:px-6 lg:px-8">
        <Link to="/" className="flex shrink-0 items-center gap-2">
          <BrandLogo size="sm" />
          <span className="display text-[13px] font-semibold leading-none text-ink">Hertex</span>
        </Link>
        <span className="hidden h-3 w-px shrink-0 bg-line sm:inline-block" />
        <nav className="hidden min-w-0 items-center gap-3.5 text-[11px] font-medium text-muted sm:flex">
          {FOOTER_QUICK_LINKS.map((link) => (
            <Link key={link.to} to={link.to} className="shrink-0 transition hover:text-ink">
              {link.label}
            </Link>
          ))}
        </nav>
        <p className="ml-auto shrink-0 text-[11px] text-muted">© {new Date().getFullYear()} Hertex</p>
      </div>
    </footer>
  )
}

export default function AppShell() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [quickOpen, setQuickOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const location = useLocation()
  const auth = useAuth()
  const { user, isSuperuser } = auth
  const can = auth.can
  const setScope = useNavPrefs((state) => state.setScope)
  const recordVisit = useNavPrefs((state) => state.recordVisit)
  const syncAccess = useNavPrefs((state) => state.syncAccess)
  const domains = useMemo(() => filterNavDomains(auth), [auth])
  const [activeDomain, setActiveDomain] = useState(() => domainForPath(location.pathname))

  useEffect(() => {
    setScope(user?.id ?? 'default')
  }, [setScope, user?.id])

  useEffect(() => {
    setActiveDomain(domainForPath(location.pathname))
    recordVisit(location.pathname)
    setQuickOpen(false)
    setMobileOpen(false)
  }, [location.pathname, recordVisit])

  useEffect(() => {
    if (!domains.some((domain) => domain.key === activeDomain)) {
      setActiveDomain(domains[0]?.key ?? 'overview')
    }
  }, [domains, activeDomain])

  useEffect(() => {
    syncAccess(allNavItems().filter((item) => canNavigate(item, auth)).map((item) => item.to))
  }, [auth, syncAccess])

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  useEffect(() => {
    const onKey = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen(true)
      }
      if (event.altKey && event.key.toLowerCase() === 'q') {
        event.preventDefault()
        setQuickOpen((value) => !value)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    const onLogout = () => useAuth.getState().expireSession()
    window.addEventListener('hertex:logout', onLogout)
    return () => window.removeEventListener('hertex:logout', onLogout)
  }, [])

  return (
    <div className="flex min-h-screen bg-canvas">
      <aside
        className={cn(
          'forest-grid fixed inset-y-0 left-0 z-40 hidden shrink-0 border-r border-white/5 transition-[width] duration-300 lg:block',
          collapsed ? 'w-[76px]' : 'w-[268px]',
        )}
      >
        <SidebarContent collapsed={collapsed} onCollapse={() => setCollapsed(true)} activeDomainKey={activeDomain} />
        {collapsed && (
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            className="absolute right-2 top-[82px] inline-flex h-7 w-7 items-center justify-center rounded-lg bg-white/10 text-white/60 hover:text-white"
            aria-label="Expand sidebar"
          >
            <PanelLeftOpen size={14} />
          </button>
        )}
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button type="button" className="absolute inset-0 bg-forest/60 backdrop-blur-sm" onClick={() => setMobileOpen(false)} aria-label="Close menu" />
          <aside className="forest-grid absolute inset-y-0 left-0 w-[280px] border-r border-white/10 shadow-2xl">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-5 z-10 rounded-lg p-2 text-white/60 hover:bg-white/10 hover:text-white"
              aria-label="Close menu"
            >
              <X size={18} />
            </button>
            <SidebarContent onNavigate={() => setMobileOpen(false)} activeDomainKey={activeDomain} />
          </aside>
        </div>
      )}

      <div className={cn('flex min-w-0 flex-1 flex-col transition-[padding] duration-300', collapsed ? 'lg:pl-[76px]' : 'lg:pl-[268px]')}>
        <header data-scrolled={scrolled} className="glass app-header sticky top-0 z-30 border-b border-line/80">
          <div className="flex h-[68px] items-center gap-3 px-4 sm:px-6 lg:px-8">
            <button
              type="button"
              className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-ink-soft lg:hidden"
              onClick={() => setMobileOpen(true)}
              aria-label="Open menu"
            >
              <Menu size={18} />
            </button>

            <div className="hidden min-w-0 items-center gap-2 text-xs text-muted sm:flex">
              <span className="font-semibold text-ink-soft">{domainByKey(activeDomain).label}</span>
              <span className="text-line">/</span>
              <span className="truncate capitalize">{location.pathname.split('/').filter(Boolean).slice(0, 2).join(' / ') || (can('analytics.dashboard.read') ? 'Command centre' : 'My workspace')}</span>
            </div>

            <div className="ml-auto flex items-center gap-2">
              <button
                type="button"
                onClick={() => setPaletteOpen(true)}
                className="hidden w-64 items-center gap-2 rounded-xl border border-line bg-surface px-3 py-2 text-left text-xs text-muted transition hover:border-primary/30 hover:text-ink-soft md:flex"
              >
                <Search size={14} />
                <span className="flex-1">Search modules…</span>
                <span className="inline-flex items-center gap-0.5 rounded border border-line bg-surface-2 px-1.5 py-0.5 text-[9px] font-bold text-muted">
                  <Command size={9} /> K
                </span>
              </button>
              <button
                type="button"
                onClick={() => setQuickOpen((value) => !value)}
                aria-expanded={quickOpen}
                title="Quick menu: pinned and recent pages (Alt + Q)"
                className={cn(
                  'inline-flex h-10 shrink-0 items-center gap-1.5 rounded-xl border px-3 text-xs font-semibold transition',
                  quickOpen
                    ? 'border-gold/50 bg-gold/10 text-ink'
                    : 'border-line bg-surface text-ink-soft hover:border-gold/40 hover:text-ink',
                )}
              >
                <Zap size={15} className="text-gold" />
                <span className="hidden sm:inline">Quick menu</span>
              </button>
              <Link to="/assistant" className="btn-secondary h-10 px-3" title="Ask the assistant">
                <Sparkles size={16} className="text-gold" />
                <span className="hidden text-xs sm:inline">Ask AI</span>
              </Link>
              <button type="button" className="relative inline-flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-ink-soft transition hover:bg-surface-2" aria-label="Notifications">
                <Bell size={16} />
                <span className="absolute right-2.5 top-2.5 h-1.5 w-1.5 rounded-full bg-accent ring-2 ring-surface" />
              </button>
              <div className="hidden items-center gap-2 rounded-xl border border-line bg-surface py-1.5 pl-1.5 pr-3 sm:flex">
                <Avatar name={user?.full_name} size="sm" />
                <div className="leading-tight">
                  <p className="max-w-[130px] truncate text-[11px] font-bold text-ink">{user?.full_name}</p>
                  <p className="text-[9px] font-semibold uppercase tracking-wider text-muted">{isSuperuser ? 'Super admin' : 'Member'}</p>
                </div>
              </div>
            </div>
          </div>

          <div className="px-4 sm:px-6 lg:px-8">
            <DomainTabs domains={domains} activeKey={activeDomain} onSelect={setActiveDomain} />
          </div>

          <QuickMenu open={quickOpen} onClose={() => setQuickOpen(false)} onOpenPalette={() => setPaletteOpen(true)} />
        </header>

        <main className="w-full flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <Outlet />
        </main>

        <ProductFooter />
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  )
}
