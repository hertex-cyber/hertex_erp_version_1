import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('CRM workflow routes are reachable from the app', () => {
  const source = read('../src/App.jsx')
  for (const path of [
    '/crm/inbox',
    '/crm/calls',
    '/crm/call-assessments',
    '/crm/social/accounts',
    '/crm/social/posts',
    '/crm/pipeline-report',
    '/crm/pipeline',
    '/crm/pipeline-config',
    '/crm/work-queue',
    '/crm/duplicates',
    '/crm/consent',
    '/crm/reports',
    '/crm/territories',
    '/crm/quotas',
    '/crm/commission-rules',
    '/crm/commissions',
    '/crm/journeys',
    '/crm/journey-enrollments',
    '/crm/email-events',
  ]) {
    assert.match(source, new RegExp(`path="${path.replaceAll('/', '\\/')}"`))
  }
})

test('CRM navigation exposes workflow surfaces with matching permissions', () => {
  const source = read('../src/lib/nav.js')
  const items = [
    "to: '/crm/inbox', icon: Inbox, permission: 'crm.inbox.read'",
    "to: '/crm/calls', icon: MessageSquare, permission: 'crm.call.read'",
    "to: '/crm/call-assessments', icon: Sparkles, permission: 'crm.call.read'",
    "to: '/crm/social/accounts', icon: Send, permission: 'crm.socialaccount.read'",
    "to: '/crm/social/posts', icon: Megaphone, permission: 'crm.socialpost.read'",
    "to: '/crm/pipeline-report', icon: BarChart3, permission: 'crm.report.read'",
    "to: '/crm/pipeline', icon: Handshake, permission: 'crm.deal.read'",
    "to: '/crm/pipeline-config', icon: SlidersHorizontal, permission: 'crm.stage.read'",
    "to: '/crm/work-queue', icon: ListChecks, permission: 'crm.activity.read'",
    "to: '/crm/consent', icon: ShieldCheck, permission: 'crm.consent.read'",
    "to: '/crm/territories', icon: Map, permission: 'crm.territory.read'",
    "to: '/crm/quotas', icon: Target, permission: 'crm.quota.read'",
    "to: '/crm/commission-rules', icon: BadgeIndianRupee, permission: 'crm.commissionrule.read'",
    "to: '/crm/commissions', icon: Wallet, permission: 'crm.commission.read'",
    "to: '/crm/journeys', icon: Workflow, permission: 'crm.journey.read'",
    "to: '/crm/email-events', icon: Send, permission: 'crm.email.read'",
  ]
  for (const item of items) assert.ok(source.includes(item), `missing nav item: ${item}`)
})

test('lead score is read-only and workflow actions use the canonical endpoints', () => {
  const source = read('../src/pages/resources/crm.jsx')
  assert.doesNotMatch(source, /name: 'score'/)
  assert.match(source, /row\.score_grade/)
  for (const endpoint of [
    '/crm/leads/${row.id}/rescore',
    '/crm/leads/${row.id}/convert',
    '/crm/deals/${row.id}/win',
    '/crm/calls/${row.id}/assess',
    '/crm/social/posts/${row.id}/approve',
    '/crm/social/posts/${row.id}/publish',
    '/crm/reports/pipeline',
  ]) {
    assert.ok(source.includes(endpoint), `missing endpoint: ${endpoint}`)
  }
})


test('CRM end-to-end surfaces call the new workflow endpoints', () => {
  const source = read('../src/pages/resources/crm.jsx')
  for (const endpoint of [
    '/crm/deals/${row.id}/advance',
    '/crm/deals/${row.id}/lose',
    '/crm/deals/${row.id}/handoff',
    '/crm/deals/${row.id}/reopen',
    '/crm/activities/work-queue',
    '/crm/activities/${row.id}/complete',
    '/crm/activities/${row.id}/cancel',
    '/crm/activities/${row.id}/remind',
    '/crm/leads/${row.id}/score-explanation',
    '/crm/leads/duplicates',
    '/crm/contacts/duplicates',
    '/crm/leads/${row.id}/merge',
    '/crm/contacts/${row.id}/merge',
    '/crm/consent/${row.id}/revoke',
    '/crm/reports/funnel',
    '/crm/reports/attribution',
    '/crm/reports/quotas',
    '/crm/reports/commissions',
    '/crm/territories',
    '/crm/quotas',
    '/crm/commission-rules',
    '/crm/commissions/${row.id}/status',
    '/crm/journeys',
    '/crm/journeys/process',
    '/crm/engagements/email',
    '/crm/email-events',
    '/crm/stages/reorder',
  ]) {
    assert.ok(source.includes(endpoint), `missing endpoint: ${endpoint}`)
  }
})
