import test from 'node:test'
import assert from 'node:assert/strict'

import {
  NAV_DOMAINS,
  NAV_GROUPS,
  PRIMARY_DOMAIN_KEYS,
  buildDomainSections,
  domainForPath,
  domainLandingPath,
  filterNavDomains,
} from '../src/lib/nav.js'
import {
  DEFAULT_PINS,
  PIN_LIMIT,
  readPrefs,
  recordVisitPaths,
  resolvePinned,
  togglePinPaths,
  writePrefs,
} from '../src/lib/nav-prefs.js'

const fullAuth = {
  can: () => true,
  canMenu: () => true,
  hasFeature: () => true,
}

const salesAuth = {
  can: (code) => ['crm.company.read', 'sales.salesorder.read', 'analytics.dashboard.read'].includes(code),
  canMenu: (key) => ['dashboard', 'crm', 'sales'].includes(key),
  hasFeature: () => true,
}

test('every navigation group belongs to exactly one domain', () => {
  const claimed = NAV_DOMAINS.flatMap((domain) => domain.groups)
  const expected = NAV_GROUPS.map((group) => group.label)
  assert.deepEqual([...claimed].sort(), [...expected].sort())
  assert.equal(new Set(claimed).size, claimed.length)
  assert.deepEqual(PRIMARY_DOMAIN_KEYS, ['overview', 'crm', 'sell', 'inventory', 'buy', 'finance', 'people', 'projects'])
})

test('domain sections preserve every item of their groups without duplicates', () => {
  for (const domain of NAV_DOMAINS) {
    const expected = NAV_GROUPS
      .filter((group) => domain.groups.includes(group.label))
      .flatMap((group) => group.items.map((item) => item.to))
    const actual = buildDomainSections(domain, fullAuth).flatMap((section) => section.items.map((item) => item.to))
    assert.deepEqual([...actual].sort(), [...expected].sort(), `missing or duplicated items in ${domain.key}`)
    assert.equal(new Set(actual).size, actual.length)
  }
})

test('domain tabs follow the active route', () => {
  assert.equal(domainForPath('/'), 'overview')
  assert.equal(domainForPath('/crm/leads'), 'crm')
  assert.equal(domainForPath('/crm/whatsapp-flows'), 'crm')
  assert.equal(domainForPath('/sales/orders'), 'sell')
  assert.equal(domainForPath('/inventory/products'), 'inventory')
  assert.equal(domainForPath('/procurement/vendors'), 'buy')
  assert.equal(domainForPath('/finance/invoices'), 'finance')
  assert.equal(domainForPath('/hr/employees'), 'people')
  assert.equal(domainForPath('/projects/tasks'), 'projects')
  assert.equal(domainForPath('/ai-calling/agents'), 'ai_calling')
  assert.equal(domainForPath('/settings/security'), 'workspace')
})

test('every domain tab has an accessible landing page in its own domain', () => {
  for (const domain of filterNavDomains(fullAuth)) {
    const landing = domainLandingPath(domain, fullAuth)
    assert.ok(landing, `missing landing for ${domain.key}`)
    assert.equal(domainForPath(landing), domain.key, `landing ${landing} belongs to the wrong domain`)
  }
  const sales = filterNavDomains(salesAuth).find((domain) => domain.key === 'crm')
  const landing = domainLandingPath(sales, salesAuth)
  assert.ok(sales.sections.some((section) => section.items.some((item) => item.to === landing)))
})

test('restricted roles only see domains and sections they can access', () => {
  const visible = filterNavDomains(salesAuth)
  const keys = visible.map((domain) => domain.key)
  assert.ok(keys.includes('overview'))
  assert.ok(keys.includes('crm'))
  assert.ok(keys.includes('sell'))
  assert.ok(!keys.includes('finance'))
  assert.ok(!keys.includes('workspace'))
  const crm = visible.find((domain) => domain.key === 'crm')
  assert.ok(crm.sections.some((section) => section.items.some((item) => item.to === '/crm/companies')))
  assert.ok(!crm.sections.some((section) => section.items.some((item) => item.to === '/crm/commissions')))
})

test('pin preferences enforce the limit, preserve custom choices and track recents', () => {
  const allowed = ['/', '/crm/leads', '/sales/orders', '/finance/invoices', '/inventory/products']
  assert.deepEqual(resolvePinned({ pinned: [], recent: [], customized: false }, allowed), DEFAULT_PINS)

  const addable = allowed.concat('/crm/companies')
  const added = togglePinPaths({ pinned: [], recent: [], customized: false }, '/crm/companies', addable)
  assert.equal(added.error, undefined)
  assert.deepEqual(added.prefs.pinned, DEFAULT_PINS.concat('/crm/companies'))

  const removed = togglePinPaths(added.prefs, '/', addable)
  assert.equal(removed.prefs.pinned.includes('/'), false)
  assert.equal(removed.prefs.customized, true)

  const fullPins = Array.from({ length: PIN_LIMIT }, (_, index) => `/page-${index}`)
  const full = { pinned: fullPins, recent: [], customized: true }
  const overflow = togglePinPaths(full, '/crm/companies', fullPins.concat('/crm/companies'))
  assert.match(overflow.error, /up to 8/)
  assert.equal(overflow.prefs, full)

  let prefs = recordVisitPaths(removed.prefs, '/sales/orders')
  prefs = recordVisitPaths(prefs, '/crm/leads')
  assert.deepEqual(prefs.recent.slice(0, 2), ['/crm/leads', '/sales/orders'])
})

test('pin preferences round-trip through storage scoped per user', () => {
  const store = new Map()
  const storage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
  }
  const prefs = { pinned: ['/crm/leads'], recent: ['/sales/orders'], customized: true }
  writePrefs('user-1', prefs, storage)
  writePrefs('user-2', { pinned: ['/finance'], recent: [], customized: true }, storage)
  assert.deepEqual(readPrefs('user-1', storage), prefs)
  assert.deepEqual(readPrefs('user-2', storage).pinned, ['/finance'])
  assert.equal(readPrefs('missing', storage).customized, false)
})
