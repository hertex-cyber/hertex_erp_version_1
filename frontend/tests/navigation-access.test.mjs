import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'

import { canNavigate, describePath, featureForMenu, filterNavGroups, menuForPath, NAV_GROUPS } from '../src/lib/nav.js'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

const salesAuth = {
  permissions: ['crm.company.read', 'sales.salesorder.read', 'analytics.dashboard.read'],
  menus: ['dashboard', 'assistant', 'crm', 'sales'],
  featureFlags: {},
  can(code) {
    return this.permissions.includes(code)
  },
  canMenu(key) {
    return this.menus.includes('*') || this.menus.includes(key)
  },
  hasFeature() {
    return true
  },
}

test('navigation descriptors derive the correct module and feature keys', () => {
  assert.equal(menuForPath('/sales/orders'), 'sales')
  assert.equal(menuForPath('/finance/reports?period=q1'), 'finance')
  assert.equal(menuForPath('/settings/security'), 'settings')
  assert.equal(featureForMenu('projects'), 'features.module.projects.enabled')
  assert.equal(describePath('/crm/companies/123').menu, 'crm')
  assert.equal(describePath('/settings/security').permission, null)
  assert.equal(describePath('/settings/security').menu, null)
})

test('employee can open account security without settings module access', () => {
  const employeeAuth = {
    permissions: ['hr.ess.use'],
    menus: ['dashboard', 'assistant', 'hr', 'projects'],
    featureFlags: {},
    can(code) { return this.permissions.includes(code) },
    canMenu(key) { return this.menus.includes('*') || this.menus.includes(key) },
    hasFeature() { return true },
  }
  assert.equal(canNavigate(describePath('/settings/security'), employeeAuth), true)
  assert.equal(canNavigate(describePath('/hr/ess'), employeeAuth), true)
  assert.equal(canNavigate(describePath('/hr/employees'), employeeAuth), false)
})

test('sales role cannot see or open restricted modules', () => {
  const visible = filterNavGroups(NAV_GROUPS, salesAuth)
  const labels = visible.flatMap((group) => group.items.map((item) => item.label))
  assert.ok(labels.includes('Companies'))
  assert.ok(labels.includes('Sales orders'))
  assert.ok(!labels.includes('Finance overview'))
  assert.ok(!labels.includes('Team'))
  assert.equal(canNavigate(describePath('/finance'), salesAuth), false)
  assert.equal(canNavigate(describePath('/hr/employees'), salesAuth), false)
  assert.equal(canNavigate(describePath('/crm/companies'), salesAuth), true)
})

test('explicit false feature flags hide a module even with full menu access', () => {
  const auth = {
    can: () => true,
    canMenu: () => true,
    hasFeature: (key) => key !== 'features.module.projects.enabled',
  }
  assert.equal(canNavigate({ menu: 'projects', feature: 'features.module.projects.enabled' }, auth), false)
  assert.equal(canNavigate({ menu: 'crm' }, auth), true)
})

test('every navigation surface uses the shared access model', () => {
  assert.match(read('../src/components/AppShell.jsx'), /filterNavGroups\(NAV_GROUPS, auth\)/)
  assert.match(read('../src/App.jsx'), /canView\(describePath\(location\.pathname\)\)/)
  assert.match(read('../src/App.jsx'), /data-testid="access-denied"/)
  assert.match(read('../src/components/settings/SettingsSubnav.jsx'), /canView\(describePath\(link\.to\)\)/)
  assert.match(read('../src/pages/settings/SettingsHubPage.jsx'), /canView\(describePath\(card\.to\)\)/)
  assert.match(read('../src/pages/Dashboard.jsx'), /canView\(describePath\(item\.to\)\)/)
  assert.match(read('../src/pages/FinanceDashboard.jsx'), /canView\(describePath\(item\.to\)\)/)
  assert.match(read('../src/pages/Assistant.jsx'), /canView\(describePath\(item\.to\)\)/)
})

test('role administration exposes menu access selection', () => {
  assert.match(read('../src/lib/lookups.js'), /menus: \{ endpoint: '\/roles\/menu\/catalog'/)
  const source = read('../src/pages/resources/settings.jsx')
  assert.match(source, /name: 'menu_keys'.*lookup: 'menus'/)
  assert.match(read('../src/store/auth.js'), /menus: data\.menus \?\? \[\]/)
  assert.match(read('../src/store/auth.js'), /featureFlags: data\.feature_flags \?\? \{\}/)
})

test('workspace team list is tenant scoped with superadmin workspace controls', () => {
  const auth = read('../src/store/auth.js')
  assert.match(auth, /tenantId: data\.tenant_id \?\? null/)
  const source = read('../src/pages/resources/settings.jsx')
  assert.match(source, /defaultFilters=\{defaultFilters\}/)
  assert.match(source, /isSuperuser && tenantId \? \{ tenant_scope: tenantId \}/)
  assert.match(source, /name: 'tenant_scope'[\s\S]*All workspaces[\s\S]*\.\.\.tenants/)
  assert.match(source, /row\.tenant_name/)
  assert.match(read('../src/lib/lookups.js'), /tenants: \{ endpoint: '\/system\/tenants'/)
})

test('demo credential autofill is gated outside local development', () => {
  const source = read('../src/pages/Auth.jsx')
  assert.match(source, /import\.meta\.env\.DEV \|\| import\.meta\.env\.VITE_SHOW_DEMO_LOGIN === 'true'/)
  assert.match(source, /\{showDemoLogin && \(/)
})

test('brand surfaces use the supplied logo asset', () => {
  assert.ok(existsSync(new URL('../public/logo-transparent-bg.png', import.meta.url)))
  assert.match(read('../src/components/BrandLogo.jsx'), /\/logo-transparent-bg\.png/)
  for (const path of [
    '../src/components/AppShell.jsx',
    '../src/pages/Auth.jsx',
    '../src/App.jsx',
  ]) {
    assert.match(read(path), /BrandLogo/)
    assert.doesNotMatch(read(path), />H</)
  }
  assert.match(read('../index.html'), /rel="icon".*logo-transparent-bg\.png/)
})

test('employee project timeline is routed, permissioned and API-wired', () => {
  assert.match(read('../src/App.jsx'), /MyTimelinePage = lazy\(\(\) => import\('\.\/pages\/resources\/projects-timeline'\)/)
  assert.match(read('../src/App.jsx'), /path="\/projects\/my-timeline" element=\{<Page><MyTimelinePage \/><\/Page>\}/)
  assert.match(read('../src/lib/nav.js'), /label: 'My timeline', to: '\/projects\/my-timeline'.*permission: 'projects\.project\.read'/)
  assert.match(read('../src/pages/resources/projects-timeline.jsx'), /api\.get\('\/projects\/my-timeline'\)/)
  assert.equal(describePath('/projects/my-timeline').menu, 'projects')
  assert.equal(describePath('/projects/my-timeline').permission, 'projects.project.read')
})
