import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import {
  buildWorkflowTemplate,
  formatDuration,
  parseContactsCsv,
  WORKFLOW_TEMPLATES,
} from '../src/lib/aiCalling.js'
import { describePath, menuForPath, NAV_GROUPS } from '../src/lib/nav.js'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('workflow templates cover the planned calling scenarios', () => {
  assert.equal(WORKFLOW_TEMPLATES.length, 10)
  assert.deepEqual(
    WORKFLOW_TEMPLATES.map((item) => item.id),
    [
      'lead_qualification',
      'product_enquiry',
      'customer_feedback',
      'csat_nps',
      'appointment_confirmation',
      'renewal_reminder',
      'delivery_feedback',
      'installation_feedback',
      'support_followup',
      'booking_confirmation',
    ],
  )
  const workflow = buildWorkflowTemplate('booking_confirmation', 'Hertex')
  assert.equal(workflow.template_id, 'booking_confirmation')
  assert.equal(workflow.config.start_step, 'introduction')
  assert.equal(workflow.config.steps[0].text.includes('Hertex'), true)
  assert.equal(workflow.config.steps.length, 6)
  assert.equal(workflow.config.fallback_step, 'callback')
})

test('contact CSV parser handles quoted fields, aliases, consent defaults and invalid rows', () => {
  const csv = [
    'phone,full_name,company,consent_status,consent_source,consent_at',
    '+91 98765 43210,"Asha Rao","Hertex, Pune",yes,web_form,2026-01-15T10:00:00Z',
    '+919876543211,Ravi,,no,,',
    'bad-phone,Invalid,,unknown,,',
    '+919876543210,Duplicate,,unknown,,',
  ].join('\n')
  const parsed = parseContactsCsv(csv)
  assert.equal(parsed.contacts.length, 2)
  assert.equal(parsed.skipped, 2)
  assert.equal(parsed.errors.length, 2)
  assert.equal(parsed.contacts[0].phone, '+919876543210')
  assert.equal(parsed.contacts[0].full_name, 'Asha Rao')
  assert.equal(parsed.contacts[0].company, 'Hertex, Pune')
  assert.equal(parsed.contacts[0].consent_status, 'consented')
  assert.equal(parsed.contacts[0].consent_at, '2026-01-15T10:00:00.000Z')
  assert.equal(parsed.contacts[1].consent_status, 'revoked')
  assert.equal(parsed.contacts[1].consent_source, null)

  const defaults = parseContactsCsv('mobile,name\n+919876543212,Meera', {
    consent_status: 'consented',
    consent_source: 'walk_in',
    consent_at: '2026-02-01T10:00',
    source: 'campaign_import',
  })
  assert.equal(defaults.contacts.length, 1)
  assert.equal(defaults.contacts[0].phone, '+919876543212')
  assert.equal(defaults.contacts[0].consent_source, 'walk_in')
  assert.equal(defaults.contacts[0].consent_at, new Date('2026-02-01T10:00').toISOString())
  assert.equal(defaults.contacts[0].source, 'campaign_import')
})

test('duration formatting covers seconds, minutes and hours', () => {
  assert.equal(formatDuration(0), '0s')
  assert.equal(formatDuration(65), '1m 5s')
  assert.equal(formatDuration(3660), '1h 1m')
})

test('AI Calling split surfaces are routed and navigable with matching permissions', () => {
  const routes = [
    ['agents', 'ai_calling.agent.read'],
    ['workflows', 'ai_calling.workflow.read'],
    ['test-calls', 'ai_calling.call.dispatch'],
    ['campaigns', 'ai_calling.campaign.read'],
    ['contacts', 'ai_calling.contact.read'],
    ['calls', 'ai_calling.call.read'],
    ['assessments', 'ai_calling.assessment.read'],
    ['providers', 'ai_calling.providerconnection.read'],
    ['integration', 'ai_calling.integration.read'],
    ['consent', 'ai_calling.suppression.read'],
    ['usage', 'ai_calling.call.read'],
    ['audit', 'ai_calling.audit.read'],
  ]
  const navItems = NAV_GROUPS.flatMap((group) => group.items)
  const appSource = read('../src/App.jsx')
  for (const [route, permission] of routes) {
    const item = navItems.find((entry) => entry.to === `/ai-calling/${route}`)
    assert.ok(item, `missing AI Calling navigation item for ${route}`)
    assert.equal(item.permission, permission)
    assert.match(appSource, new RegExp(`path="${route}(?:/:[a-zA-Z]+)?"`))
  }
  assert.equal(describePath('/ai-calling/campaigns/abc').permission, 'ai_calling.campaign.read')
  assert.equal(describePath('/ai-calling/agents/abc').permission, 'ai_calling.agent.read')
  assert.equal(describePath('/ai-calling/calls/abc').permission, 'ai_calling.call.read')
  assert.equal(describePath('/ai-calling/workflows/abc').permission, 'ai_calling.workflow.read')
  assert.equal(menuForPath('/ai-calling/usage'), 'ai_calling')
  assert.match(appSource, /module\.AiCallingLayout/)
})

test('AI Calling pages use the dedicated split modules and shared layout', () => {
  const shared = read('../src/pages/ai-calling/shared.jsx')
  assert.match(shared, /export function AiCallingLayout/)
  assert.match(shared, /AI_CALLING_NAV.filter\(\(item\) => canNavigate\(item, auth\)\)/)
  for (const page of [
    'OverviewPage',
    'AgentsPage',
    'AgentEditorPage',
    'WorkflowsPage',
    'WorkflowEditorPage',
    'TestCallsPage',
    'CampaignsPage',
    'CampaignDetailPage',
    'ContactsPage',
    'CallsPage',
    'CallDetailPage',
    'AssessmentsPage',
    'ProvidersPage',
    'IntegrationPage',
    'ConsentPage',
    'UsagePage',
    'AuditPage',
  ]) {
    const source = read(`../src/pages/ai-calling/${page}.jsx`)
    assert.match(source, /from '\.\/shared'/)
  }
})
