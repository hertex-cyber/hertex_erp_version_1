import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('all sixteen plan report endpoints are wired literally', () => {
  const source = read('../src/pages/resources/projects-reports.jsx')
  const endpoints = [
    'health',
    'budget_vs_actual',
    'earned_value',
    'utilisation',
    'workload',
    'unbilled_wip',
    'billing_leakage',
    'velocity',
    'cycle_lead_time',
    'cumulative_flow',
    'throughput_rework',
    'risk_heatmap',
    'milestone_schedule',
    'timesheet_compliance',
    'portfolio_benefits',
    'ai_governance',
  ]
  for (const key of endpoints) {
    assert.ok(source.includes(`'/projects/reports/${key}'`), `missing endpoint for ${key}`)
  }
})

test('governance is reachable from navigation, reports and the assistant', () => {
  assert.match(read('../src/lib/nav.js'), /report=ai_governance/)
  assert.match(read('../src/pages/resources/projects-reports.jsx'), /AI review queue/)
  assert.match(read('../src/pages/Assistant.jsx'), /AI governance/)
})

test('AI execution UI keeps human control and blocks prohibited actions', () => {
  const source = read('../src/pages/resources/projects.jsx')
  assert.match(source, /isProhibitedAiAction\(row\)/)
  assert.match(source, /reversal_reference/)
  assert.match(source, /on_behalf_of_id/)
  assert.match(source, /proposed_json/)
})

test('project money surfaces use restricted currency-aware formatting', () => {
  const source = read('../src/pages/resources/projects.jsx')
  assert.match(source, /currency=\{row\.currency \?\? row\.project_currency\} restricted/)
  assert.match(read('../src/components/cells.jsx'), /money\(value, \{ precise, currency, restricted \}\)/)
})

test('statutory payroll and hiring screens are routed and navigable', () => {
  const app = read('../src/App.jsx')
  const nav = read('../src/lib/nav.js')
  assert.match(app, /path="\/hr\/payroll"/)
  assert.match(app, /path="\/hr\/recruitment"/)
  assert.match(nav, /to: '\/hr\/payroll', icon: Wallet, permission: 'hr\.payrollrun\.read'/)
  assert.match(nav, /to: '\/hr\/recruitment', icon: BriefcaseBusiness, permission: 'hr\.recruitment\.read'/)
})

test('HR workflow screens call the canonical lifecycle endpoints', () => {
  const source = read('../src/pages/resources/hr.jsx')
  assert.ok(source.includes('/hr/payroll-runs/${row.id}/${step}'))
  assert.ok(source.includes('/hr/requisitions/${row.id}/${step}'))
  for (const step of ['generate', 'review', 'finalize', 'pay', 'close', 'submit', 'decision', 'publish']) {
    assert.ok(source.includes(`'${step}'`), `missing workflow step: ${step}`)
  }
})


test('HR forms match backend workflow schemas', () => {
  const source = read('../src/pages/resources/hr.jsx')
  for (const enumValue of [
    'draft',
    'active',
    'inactive',
    'on_leave',
    'notice_period',
    'exited',
    'consumed',
    'cancelled',
  ]) {
    assert.ok(source.includes(`'${enumValue}'`), `missing HR status enum: ${enumValue}`)
  }
  assert.ok(source.includes('payment_reference'))
  assert.ok(source.includes("api.post(`/hr/leave-requests/${row.id}/${step}`, body ?? {})"))
  assert.ok(source.includes('/hr/employees/${row.id}/${step}'))
  assert.ok(source.includes('budget_min'))
  assert.ok(source.includes('budget_max'))
  assert.ok(!source.includes('budget_amount'))
  assert.ok(!source.includes("reason: ''"))
  assert.ok(source.includes("rule_set_id"))
})


test('HR compliance, statutory rules and outbox screens are wired to canonical APIs', () => {
  const source = read('../src/pages/resources/hr.jsx')
  const app = read('../src/App.jsx')
  const nav = read('../src/lib/nav.js')
  for (const route of ['/hr/compliance', '/hr/statutory-rules', '/hr/outbox']) {
    assert.ok(app.includes(`path="${route}"`), `missing route: ${route}`)
  }
  assert.ok(nav.includes("to: '/hr/compliance'"))
  assert.ok(nav.includes("to: '/hr/statutory-rules'"))
  assert.ok(nav.includes("to: '/hr/outbox'"))
  for (const endpoint of [
    '/hr/compliance/reports/generate',
    '/hr/compliance/reports/${report.id}/file',
    '/hr/compliance/challans',
    '/hr/compliance/challans/${row.id}/pay',
    '/hr/compliance/calendar',
    '/hr/statutory-rule-sets/${row.id}/activate',
    '/hr/outbox/dispatch',
    '/hr/outbox/${row.id}/retry',
  ]) {
    assert.ok(source.includes(endpoint), `missing HR endpoint: ${endpoint}`)
  }
})

test('HR enterprise extension routes, ESS/MSS and reports are navigable', () => {
  const app = read('../src/App.jsx')
  const nav = read('../src/lib/nav.js')
  for (const route of [
    '/hr/employees/:id',
    '/hr/shifts',
    '/hr/leave-admin',
    '/hr/recruitment-ops',
    '/hr/statutory-registers',
    '/hr/reports',
    '/hr/ess',
    '/hr/mss',
    '/careers',
  ]) {
    assert.ok(app.includes(`path="${route}"`), `missing route: ${route}`)
  }
  for (const item of [
    "to: '/hr/ess', icon: UserRound, permission: 'hr.ess.use'",
    "to: '/hr/mss', icon: Users, permission: 'hr.mss.use'",
    "to: '/hr/shifts', icon: CalendarCheck, permission: 'hr.attendance.read'",
    "to: '/hr/leave-admin', icon: CalendarDays, permission: 'hr.leavepolicy.read'",
    "to: '/hr/recruitment-ops', icon: BriefcaseBusiness, permission: 'hr.recruitment.read'",
    "to: '/hr/statutory-registers', icon: ShieldCheck, permission: 'hr.compliance.read'",
    "to: '/hr/reports', icon: BarChart3, permission: 'hr.employee.read'",
  ]) {
    assert.ok(nav.includes(item), `missing nav item: ${item}`)
  }
})

test('HR employee, time, leave, payroll and statutory extension APIs are wired', () => {
  const workspace = read('../src/pages/resources/hr-workspace.jsx')
  const hr = read('../src/pages/resources/hr.jsx')
  const source = `${workspace}\n${hr}`
  for (const endpoint of [
    '/hr/employees/${id}/movements',
    '/hr/employees/${id}/documents',
    '/hr/employees/${id}/exit-settlements',
    '/hr/employees/${id}/provision-user',
    '/hr/employees/${id}/rehire',
    '/hr/employee-documents/${row.id}/verify',
    '/hr/exit-settlements/${row.id}/approve',
    '/hr/exit-settlements/${row.id}/pay',
    '/hr/shifts',
    '/hr/holidays',
    '/hr/attendance/rosters',
    '/hr/attendance/comp-off-credits',
    '/hr/attendance/regularize',
    '/hr/attendance/exceptions',
    '/hr/leave-policies',
    '/hr/leave-balances',
    '/hr/leave-ledger',
    '/hr/leave-encashments',
    '/hr/leave-carry-forward',
    '/hr/leave-calendar',
    '/hr/payroll-runs/${row.id}/bank-export',
    '/hr/payroll-runs/${row.id}/remittance',
    '/hr/payroll-runs/${row.id}/cost-center-allocation',
    '/hr/payslips/${row.id}/detail',
    '/hr/payslips/${row.id}/export',
    '/hr/statutory/registers/',
    '/hr/compliance/form16/',
    '/hr/statutory/gratuity/',
    '/hr/reports/',
    '/hr/analytics/adverse-impact',
  ]) {
    assert.ok(source.includes(endpoint), `missing extension endpoint: ${endpoint}`)
  }
})

test('ESS, MSS and recruitment operations cover the enterprise workflows', () => {
  const talent = read('../src/pages/resources/hr-talent.jsx')
  for (const endpoint of [
    '/hr/ess/me',
    '/hr/ess/payslips',
    '/hr/ess/leave-requests',
    '/hr/ess/attendance',
    '/hr/ess/form16/',
    '/hr/mss/team',
    '/hr/mss/approvals',
    '/hr/mss/leave-requests/',
    '/hr/mss/attendance-exceptions',
    '/hr/job-postings/',
    '/hr/candidates/',
    '/consent',
    '/talent-pool',
    '/duplicates',
    '/fit-score',
    '/hr/applications/',
    '/hr/interviews/',
    '/hr/interviews/conflicts',
    '/hr/offers/',
    '/expiring',
    '/hr/careers/',
  ]) {
    assert.ok(talent.includes(endpoint), `missing recruitment/ESS endpoint: ${endpoint}`)
  }
})
