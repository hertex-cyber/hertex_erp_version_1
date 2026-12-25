import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const page = read('../src/pages/marketing/WhatsAppAutomationPage.jsx')
const app = read('../src/App.jsx')
const nav = read('../src/lib/nav.js')

test('whatsapp page uses feature gate and hides write actions when disabled', () => {
  assert.match(page, /features\.module\.marketing\.whatsapp\.enabled/)
  assert.match(page, /hasFeature\('features\.module\.marketing\.whatsapp\.enabled'\)/)
  assert.match(page, /writesDisabled/)
  assert.match(page, /WhatsApp automation is disabled for this workspace/)
})

test('whatsapp page covers account lifecycle and default selection', () => {
  assert.match(page, /api\.get\('\/integrations\/whatsapp\/accounts'/)
  assert.match(page, /api\.post\('\/integrations\/whatsapp\/accounts'/)
  assert.match(page, /\/integrations\/whatsapp\/accounts\/\$\{accountId\}\/\$\{action\}/)
  assert.match(page, /accountAction\(account\.id, 'refresh'/)
  assert.match(page, /accountAction\(account\.id, 'validate'/)
  assert.match(page, /accountAction\(account\.id, 'subscribe'/)
  assert.match(page, /accountAction\(account\.id, 'sync-templates'/)
  assert.match(page, /api\.patch\(`\/integrations\/whatsapp\/accounts\/\$\{accountId\}`/)
  assert.match(page, /\/integrations\/whatsapp\/accounts\/\$\{account\.id\}\/disconnect/)
  assert.match(page, /window\.confirm\('Disconnect this WhatsApp account/)
})

test('whatsapp page edits template body parameter mapping', () => {
  assert.match(page, /api\.get\('\/marketing\/templates'/)
  assert.match(page, /parameter_mapping: \{ \.\.\.\(version\.parameter_mapping \|\| \{\}\), body: names \}/)
  assert.match(page, /api\.patch\(`\/marketing\/templates\/\$\{template\.id\}`/)
  assert.match(page, /mappingDrafts/)
  assert.match(page, /Body variable mapping/)
  assert.match(page, /api\.post\(`\/marketing\/templates\/\$\{template\.id\}\/versions\/\$\{version\.id\}\/submit`/)
  assert.match(page, /provider_status: 'approved'/)
})

test('whatsapp page supports campaign scheduling, control and replay', () => {
  assert.match(page, /scheduled_at: campaignForm\.scheduled_at \? new Date\(campaignForm\.scheduled_at\)\.toISOString\(\) : null/)
  assert.match(page, /Scheduled launch \(optional\)/)
  assert.match(page, /campaignAction\(campaign\.id, 'launch'\)/)
  assert.match(page, /campaignAction\(campaign\.id, 'pause'\)/)
  assert.match(page, /campaignAction\(campaign\.id, 'resume'\)/)
  assert.match(page, /\/marketing\/campaigns\/\$\{campaign\.id\}\/recipients/)
  assert.match(page, /\/marketing\/recipients\/\$\{recipient\.id\}\/replay/)
  assert.match(page, /\/marketing\/campaigns\/\$\{campaignId\}\/test-send/)
})

test('whatsapp page manages suppressions and routes are feature gated', () => {
  assert.match(page, /api\.get\('\/marketing\/suppressions'/)
  assert.match(page, /api\.post\('\/marketing\/suppressions'/)
  assert.match(page, /api\.patch\(`\/marketing\/suppressions\/\$\{suppression\.id\}`/)
  assert.match(page, /is_active: !suppression\.is_active/)
  assert.match(page, /WhatsApp suppression list/)
  assert.match(app, /import\('\.\/pages\/marketing\/WhatsAppAutomationPage'\)/)
  assert.ok(app.includes('path="/marketing/whatsapp"'))
  assert.ok(nav.includes("to: '/marketing/whatsapp'"))
  assert.ok(nav.includes("permission: 'marketing.whatsapp.account.read'"))
  assert.ok(nav.includes("feature: 'features.module.marketing.whatsapp.enabled'"))
})
