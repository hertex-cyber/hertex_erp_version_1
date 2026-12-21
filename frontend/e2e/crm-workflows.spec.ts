import { test, expect } from '@playwright/test'

const CREDENTIALS = { email: 'admin@hertex.dev', password: 'Admin@12345' }

const ROUTES = [
  ['/crm/inbox', 'Unified inbox'],
  ['/crm/calls', 'Calls'],
  ['/crm/call-assessments', 'Call assessments'],
  ['/crm/social/accounts', 'Social accounts'],
  ['/crm/social/posts', 'Social publishing'],
  ['/crm/pipeline-report', 'Pipeline report'],
  ['/crm/pipeline', 'Pipeline board'],
  ['/crm/pipeline-config', 'Pipeline configuration'],
  ['/crm/work-queue', 'Activity work queue'],
  ['/crm/duplicates', 'Duplicates'],
  ['/crm/consent', 'Consent ledger'],
  ['/crm/reports', 'CRM reports'],
  ['/crm/territories', 'Territories'],
  ['/crm/quotas', 'Quotas'],
  ['/crm/commission-rules', 'Commission rules'],
  ['/crm/commissions', 'Commissions'],
  ['/crm/journeys', 'Customer journeys'],
  ['/crm/journey-enrollments', 'Journey enrollments'],
  ['/crm/email-events', 'Email events'],
  ['/crm/attribution', 'Campaign attribution & ROI'],
  ['/crm/operations', 'CRM operations health'],
  ['/crm/routing', 'Routing pools'],
  ['/crm/forecast', 'Sales forecast'],
  ['/crm/qualification', 'Lead qualification'],
  ['/crm/lifecycle', 'Lifecycle stages'],
]

test('CRM workflow screens open instead of falling through to 404', async ({ page }) => {
  test.setTimeout(120000)
  await page.goto('/login')
  await page.getByPlaceholder('you@company.com').fill(CREDENTIALS.email)
  await page.getByPlaceholder('••••••••').fill(CREDENTIALS.password)
  await page.getByRole('button', { name: /sign in|login/i }).click()
  await expect(page).not.toHaveURL(/\/login$/)
  await page.waitForLoadState('networkidle')

  for (const [path, heading] of ROUTES) {
    await page.goto(path)
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: '404', exact: true })).toHaveCount(0)
  }
})
