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

test('HR P2 HCM workspace, analytics export and ESS growth surfaces work', async ({ browser, playwright, baseURL }) => {
  test.setTimeout(180000)
  const { api, token } = await adminSession(playwright, baseURL)
  const marker = `${Date.now().toString(36)}${Math.floor(Math.random() * 1000)}`
  const employeeEmail = `hr-p2-e2e-${marker}@example.com`
  const cycleName = `E2E Review ${marker}`

  try {
    const cycle = await apiJson(api, token, '/hr/review-cycles', {
      method: 'POST',
      data: {
        name: cycleName,
        cycle_type: 'annual',
        start_date: '2026-01-01',
        end_date: '2026-12-31',
        description: 'Playwright P2 cycle',
      },
    })
    expect(cycle.id).toBeTruthy()

    const employee = await apiJson(api, token, '/hr/employees', {
      method: 'POST',
      data: {
        employee_code: `P2-${marker}`.slice(0, 50),
        first_name: 'Growth',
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

    const adminContext = await browser.newContext({ baseURL })
    const adminPage = await adminContext.newPage()
    await login(adminPage, CREDENTIALS.email, CREDENTIALS.password)
    await adminPage.goto('/hr/hcm')
    await expect(adminPage.getByRole('heading', { name: 'Enterprise HCM', exact: true })).toBeVisible()
    await expect(adminPage.getByText(cycleName, { exact: true })).toBeVisible()

    await adminPage.getByRole('button', { name: 'Analytics & exports', exact: true }).click()
    await expect(adminPage.getByText('CSV warehouse exports', { exact: true })).toBeVisible()
    await expect(adminPage.getByText('Active employees', { exact: true })).toBeVisible()
    const downloadPromise = adminPage.waitForEvent('download')
    await adminPage.getByRole('button', { name: 'Employees CSV', exact: true }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toBe('hr-employees.csv')

    await adminContext.close()

    const employeeContext = await browser.newContext({ baseURL })
    const employeePage = await employeeContext.newPage()
    await login(employeePage, employeeEmail, tempPassword)
    await employeePage.goto('/hr/ess')
    await expect(employeePage.getByRole('heading', { name: /Welcome, Growth/ })).toBeVisible()
    await employeePage.getByRole('button', { name: 'Growth & benefits', exact: true }).click()
    await expect(employeePage.getByRole('heading', { name: 'My goals (0)', exact: true })).toBeVisible()
    await expect(employeePage.getByRole('heading', { name: 'My learning (0)', exact: true })).toBeVisible()
    await expect(employeePage.getByRole('heading', { name: 'My benefits (0)', exact: true })).toBeVisible()
    await expect(employeePage.getByRole('heading', { name: 'My reimbursements (0)', exact: true })).toBeVisible()

    await employeePage.getByRole('button', { name: 'New reimbursement claim', exact: true }).click()
    const dialog = employeePage.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await dialog.getByLabel('Amount').fill('1250')
    await dialog.getByLabel('Description').fill(`E2E claim ${marker}`)
    await dialog.getByRole('button', { name: 'Submit', exact: true }).click()
    await expect(employeePage.getByText('Reimbursement submitted', { exact: true })).toBeVisible()
    await expect(employeePage.getByText(`E2E claim ${marker}`, { exact: true })).toBeVisible()

    await employeeContext.close()
  } finally {
    await api.dispose()
  }
})
