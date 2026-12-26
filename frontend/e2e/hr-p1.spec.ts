import { test, expect } from '@playwright/test'

const CREDENTIALS = { email: 'admin@hertex.dev', password: 'Admin@12345' }
const API_PREFIX = '/api/v1'

async function login(page, email, password) {
  await page.goto('/login')
  await page.getByPlaceholder('you@company.com').fill(email)
  await page.getByPlaceholder('••••••••').fill(password)
  await page.getByRole('button', { name: /sign in|login/i }).click()
  await expect(page).not.toHaveURL(/\/login$/)
  await page.waitForLoadState('networkidle')
}

async function adminSession(playwright, baseURL) {
  const api = await playwright.request.newContext({ baseURL })
  const response = await api.post(`${API_PREFIX}/auth/login`, { data: CREDENTIALS })
  const body = await response.json()
  expect(response.ok(), JSON.stringify(body)).toBeTruthy()
  return { api, token: body.access_token }
}

async function apiJson(api, token, path, init = {}) {
  const response = await api.fetch(`${API_PREFIX}${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${token}`,
      ...(init.headers || {}),
    },
  })
  const text = await response.text()
  expect(response.ok(), `${path} failed ${response.status()}: ${text}`).toBeTruthy()
  return text ? JSON.parse(text) : null
}

test('HR positions, org chart and attendance import screens work', async ({ page }) => {
  test.setTimeout(120000)
  await login(page, CREDENTIALS.email, CREDENTIALS.password)

  await page.goto('/hr/positions')
  await expect(page.getByRole('heading', { name: 'Positions & org chart', exact: true })).toBeVisible()
  const marker = Date.now().toString(36).toUpperCase()
  await page.getByRole('button', { name: 'New position' }).first().click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Position code').fill(`POS-${marker}`)
  await dialog.getByLabel('Title').fill(`E2E Position ${marker}`)
  await dialog.getByRole('button', { name: 'Create record' }).click()
  await expect(page.getByText('Record created', { exact: true })).toBeVisible()
  await expect(page.getByText(`POS-${marker}`, { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Org chart', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Department hierarchy', exact: true })).toBeVisible()

  await page.goto('/hr/shifts')
  await expect(page.getByRole('heading', { name: 'Time & attendance setup', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'ESSL / CSV import', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'ESSL device sync', exact: true })).toBeVisible()
  await expect(page.getByText(/Import batches \(/)).toBeVisible()
})

test('employee submits tax declaration and HR verifies it', async ({ browser, playwright, baseURL }) => {
  test.setTimeout(180000)
  const { api, token } = await adminSession(playwright, baseURL)
  const marker = `${Date.now().toString(36)}${Math.floor(Math.random() * 1000)}`
  const startYear = 4000 + Math.floor(Math.random() * 5000)
  const financialYear = `${startYear}-${String((startYear + 1) % 100).padStart(2, '0')}`
  const employeeEmail = `hr-e2e-${marker}@example.com`

  try {
    const employee = await apiJson(api, token, '/hr/employees', {
      method: 'POST',
      data: {
        employee_code: `E2E-${marker}`.slice(0, 50),
        first_name: 'Tax',
        last_name: `E2E ${marker}`,
        email: employeeEmail,
        status: 'active',
      },
    })
    const provisioned = await apiJson(api, token, `/hr/employees/${employee.id}/provision-user`, {
      method: 'POST',
      data: { email: employeeEmail, menu_keys: [] },
    })
    const tempPassword = provisioned.temporary_password

    const employeeContext = await browser.newContext({ baseURL })
    const employeePage = await employeeContext.newPage()
    await login(employeePage, employeeEmail, tempPassword)
    await employeePage.goto('/hr/ess')
    await expect(employeePage.getByRole('heading', { name: /Welcome, Tax/ })).toBeVisible()
    await employeePage.getByRole('button', { name: 'Tax & declarations', exact: true }).click()
    await employeePage.locator('input[placeholder="2026-27"]').first().fill(financialYear)
    await employeePage.getByRole('button', { name: 'Load', exact: true }).click()
    await expect(employeePage.getByText('New declaration', { exact: true })).toBeVisible()
    await employeePage.getByLabel('Section 80C').fill('50000')
    await employeePage.getByRole('button', { name: 'Save draft', exact: true }).click()
    await expect(employeePage.getByText('Draft saved', { exact: true })).toBeVisible()
    await employeePage.getByRole('button', { name: 'Submit declaration', exact: true }).click()
    await expect(employeePage.getByText('Declaration submitted', { exact: true })).toBeVisible()
    const employeeRow = employeePage.locator('tbody tr', { hasText: financialYear })
    await expect(employeeRow).toContainText(/submitted/i)

    const adminContext = await browser.newContext({ baseURL })
    const adminPage = await adminContext.newPage()
    await login(adminPage, CREDENTIALS.email, CREDENTIALS.password)
    await adminPage.goto('/hr/tax-declarations')
    await expect(adminPage.getByRole('heading', { name: 'Tax declarations', exact: true })).toBeVisible()
    const pendingRow = adminPage.locator('tbody tr', { hasText: financialYear })
    await expect(pendingRow).toBeVisible()
    await pendingRow.getByRole('button', { name: 'Verify', exact: true }).click()
    const verifyDialog = adminPage.getByRole('dialog')
    await expect(verifyDialog).toBeVisible()
    await verifyDialog.getByLabel('Reviewer notes').fill('E2E verification')
    await verifyDialog.getByRole('button', { name: 'Verify', exact: true }).click()
    await expect(adminPage.getByText('Declaration verified', { exact: true })).toBeVisible()

    await employeePage.reload()
    await employeePage.waitForLoadState('networkidle')
    await employeePage.getByRole('button', { name: 'Tax & declarations', exact: true }).click()
    await expect(employeePage.locator('tbody tr', { hasText: financialYear })).toContainText(/verified/i)

    await adminContext.close()
    await employeeContext.close()
  } finally {
    await api.dispose()
  }
})
