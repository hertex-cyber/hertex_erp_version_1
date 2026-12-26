import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('HR P2 HCM screen is routed, navigable and API-wired', () => {
  const app = read('../src/App.jsx')
  const nav = read('../src/lib/nav.js')
  const hcm = read('../src/pages/resources/hr-hcm.jsx')

  assert.match(app, /const HcmPage = lazy\(\(\) => import\('\.\/pages\/resources\/hr-hcm'\)/)
  assert.match(app, /path="\/hr\/hcm"/)
  assert.match(nav, /label: 'Enterprise HCM', to: '\/hr\/hcm'/)
  assert.match(nav, /to: '\/hr\/hcm', icon: Target, permission: 'hr.reviewcycle.read'/)

  const endpoints = [
    '/hr/review-cycles',
    '/hr/goals',
    '/hr/performance-reviews',
    '/hr/feedback',
    '/hr/benefit-plans',
    '/hr/benefit-enrollments',
    '/hr/reimbursement-claims',
    '/hr/employee-loans',
    '/hr/courses',
    '/hr/course-assignments',
    '/hr/learning/compliance-summary',
    '/hr/employee-cases',
    '/hr/case-actions',
    '/hr/headcount-plans',
    '/hr/succession-plans',
    '/hr/succession-candidates',
    '/hr/compensation-benchmarks',
    '/hr/compensation/benchmarks/analysis',
    '/hr/analytics/summary',
    '/hr/analytics/export',
  ]
  for (const endpoint of endpoints) {
    assert.ok(hcm.includes(endpoint), `missing HCM endpoint: ${endpoint}`)
  }

  for (const action of ['launch', 'self-review', 'manager-review', 'acknowledge', 'submit', 'pay', 'repayment', 'progress', 'assign', 'close', 'decision']) {
    assert.ok(hcm.includes(`/${action}`), `missing HCM workflow action: ${action}`)
  }
})

test('ESS covers P2 goals, learning, benefits and reimbursements', () => {
  const talent = read('../src/pages/resources/hr-talent.jsx')

  for (const endpoint of [
    '/hr/ess/goals',
    '/hr/ess/learning',
    '/hr/ess/benefits',
    '/hr/ess/reimbursements',
  ]) {
    assert.ok(talent.includes(endpoint), `missing ESS endpoint: ${endpoint}`)
  }
  assert.match(talent, /Growth & benefits/)
  assert.match(talent, /New reimbursement claim/)
})
