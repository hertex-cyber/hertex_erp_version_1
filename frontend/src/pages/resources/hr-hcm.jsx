import { useEffect, useState } from 'react'
import {
  BarChart3,
  BadgeCheck,
  BookOpen,
  BriefcaseBusiness,
  ClipboardList,
  Download,
  FileText,
  RefreshCw,
  ShieldCheck,
  Target,
  UserRound,
  Wallet,
  XCircle,
} from 'lucide-react'
import { Badge, EmptyState, Modal, PageHeader, SectionCard, Spinner } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { dateLabel } from '../../lib/format'
import { toast } from '../../store/toast'

const isoToday = () => new Date().toISOString().slice(0, 10)

const TABS = [
  { id: 'performance', label: 'Performance', icon: Target },
  { id: 'benefits', label: 'Benefits & claims', icon: Wallet },
  { id: 'learning', label: 'Learning', icon: BookOpen },
  { id: 'relations', label: 'Employee relations', icon: ShieldCheck },
  { id: 'workforce', label: 'Workforce planning', icon: BriefcaseBusiness },
  { id: 'analytics', label: 'Analytics & exports', icon: BarChart3 },
]

const PERFORMANCE_CYCLE_TYPES = [
  { value: 'annual', label: 'Annual' },
  { value: 'mid_year', label: 'Mid-year' },
  { value: 'quarterly', label: 'Quarterly' },
  { value: 'probation', label: 'Probation' },
]

const GOAL_TYPES = [
  { value: 'goal', label: 'Goal' },
  { value: 'okr', label: 'OKR' },
  { value: 'kra', label: 'KRA' },
  { value: 'development', label: 'Development' },
]

const RELATIONSHIPS = [
  { value: 'peer', label: 'Peer' },
  { value: 'manager', label: 'Manager' },
  { value: 'direct_report', label: 'Direct report' },
  { value: 'self', label: 'Self' },
  { value: 'customer', label: 'Customer' },
]

const PLAN_TYPES = [
  { value: 'health_insurance', label: 'Health insurance' },
  { value: 'life_insurance', label: 'Life insurance' },
  { value: 'retirement', label: 'Retirement' },
  { value: 'wellness', label: 'Wellness' },
  { value: 'other', label: 'Other' },
]

const CLAIM_TYPES = [
  { value: 'travel', label: 'Travel' },
  { value: 'food', label: 'Food' },
  { value: 'medical', label: 'Medical' },
  { value: 'communication', label: 'Communication' },
  { value: 'other', label: 'Other' },
]

const LOAN_TYPES = [
  { value: 'advance', label: 'Advance' },
  { value: 'loan', label: 'Loan' },
  { value: 'salary_advance', label: 'Salary advance' },
]

const COURSE_TYPES = [
  { value: 'self_paced', label: 'Self paced' },
  { value: 'instructor_led', label: 'Instructor led' },
  { value: 'external', label: 'External' },
]

const COURSE_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'published', label: 'Published' },
  { value: 'archived', label: 'Archived' },
]

const CASE_TYPES = [
  { value: 'grievance', label: 'Grievance' },
  { value: 'posh', label: 'POSH' },
  { value: 'disciplinary', label: 'Disciplinary' },
  { value: 'investigation', label: 'Investigation' },
]

const CASE_STATUS_OPTIONS = [
  { value: 'resolved', label: 'Resolved' },
  { value: 'closed', label: 'Closed' },
]

const PRIORITY_OPTIONS = [
  { value: 'low', label: 'Low' },
  { value: 'normal', label: 'Normal' },
  { value: 'high', label: 'High' },
  { value: 'critical', label: 'Critical' },
]

const CONFIDENTIALITY_OPTIONS = [
  { value: 'standard', label: 'Standard' },
  { value: 'confidential', label: 'Confidential' },
  { value: 'restricted', label: 'Restricted' },
]

const CRITICALITY_OPTIONS = [
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'critical', label: 'Critical' },
]

const READINESS_OPTIONS = [
  { value: 'ready_now', label: 'Ready now' },
  { value: '1_year', label: '1 year' },
  { value: '2_years', label: '2 years' },
]

const BENCHMARK_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'active', label: 'Active' },
  { value: 'expired', label: 'Expired' },
]

const EXPORTS = [
  { dataset: 'employees', label: 'Employees' },
  { dataset: 'performance', label: 'Performance' },
  { dataset: 'learning', label: 'Learning' },
  { dataset: 'benefits', label: 'Benefits' },
  { dataset: 'cases', label: 'Cases' },
  { dataset: 'compensation', label: 'Compensation' },
]

function itemsOf(response) {
  return response?.data?.items ?? []
}

function DataTable({ rows, columns, empty = 'No records found.' }) {
  if (!rows?.length) {
    return <div className="p-6 text-center text-sm text-muted">{empty}</div>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft">
            {columns.map((column) => (
              <th key={column.key} className="px-4 py-3 font-semibold">{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-b border-line/60 align-top last:border-0">
              {columns.map((column) => (
                <td key={column.key} className="px-4 py-3">
                  {column.render ? column.render(row) : row[column.key] ?? '—'}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function FieldInput({ field, value, onChange }) {
  if (field.type === 'checkbox') {
    return (
      <label className="flex items-center gap-2 text-sm text-ink">
        <input
          type="checkbox"
          className="h-4 w-4 rounded border-line"
          checked={Boolean(value)}
          onChange={(event) => onChange(event.target.checked)}
        />
        {field.label}
      </label>
    )
  }
  const options = field.options ?? []
  const renderOptions = options.map((option) => {
    if (typeof option === 'string') return <option key={option} value={option}>{option}</option>
    return <option key={option.value} value={option.value}>{option.label}</option>
  })
  return (
    <label className="block text-xs font-semibold text-ink-soft">
      {field.label}
      {field.required && <span className="text-rose-500"> *</span>}
      {field.type === 'select' ? (
        <select
          className="input mt-1.5"
          value={value ?? ''}
          onChange={(event) => onChange(event.target.value)}
        >
          {!field.required && <option value="">—</option>}
          {field.placeholder && field.required && <option value="">{field.placeholder}</option>}
          {renderOptions}
        </select>
      ) : field.type === 'textarea' ? (
        <textarea
          className="input mt-1.5 min-h-24"
          value={value ?? ''}
          placeholder={field.placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          className="input mt-1.5"
          type={field.type === 'number' ? 'number' : field.type === 'date' ? 'date' : 'text'}
          step={field.type === 'number' ? 'any' : undefined}
          value={value ?? ''}
          placeholder={field.placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  )
}

function SummaryTile({ label, value, hint }) {
  return (
    <div className="card p-4">
      <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-muted">{label}</p>
      <p className="display mt-1.5 text-2xl font-semibold text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  )
}

export function HcmPage() {
  const [tab, setTab] = useState('performance')
  const [data, setData] = useState({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [form, setForm] = useState(null)
  const [analysis, setAnalysis] = useState(null)
  const [analysisEmployeeId, setAnalysisEmployeeId] = useState('')

  const employees = data.employees ?? []

  const employeeName = (id) => {
    const employee = employees.find((item) => item.id === id)
    if (!employee) return id ? String(id).slice(0, 8) : '—'
    return `${employee.employee_code} — ${employee.first_name} ${employee.last_name ?? ''}`.trim()
  }

  const employeeOptions = employees.map((employee) => ({
    value: employee.id,
    label: employeeName(employee.id),
  }))

  const loadTab = async (target = tab, silent = false) => {
    if (!silent) setLoading(true)
    setError(null)
    try {
      if (target === 'performance') {
        const [employeeResponse, cycleResponse, goalResponse, reviewResponse, feedbackResponse] = await Promise.all([
          api.get('/hr/employees', { params: { size: 200 } }),
          api.get('/hr/review-cycles', { params: { size: 100 } }),
          api.get('/hr/goals', { params: { size: 100 } }),
          api.get('/hr/performance-reviews', { params: { size: 100 } }),
          api.get('/hr/feedback', { params: { size: 100 } }),
        ])
        setData((current) => ({
          ...current,
          employees: itemsOf(employeeResponse),
          cycles: itemsOf(cycleResponse),
          goals: itemsOf(goalResponse),
          reviews: itemsOf(reviewResponse),
          feedback: itemsOf(feedbackResponse),
        }))
      } else if (target === 'benefits') {
        const [employeeResponse, planResponse, enrollmentResponse, claimResponse, loanResponse] = await Promise.all([
          api.get('/hr/employees', { params: { size: 200 } }),
          api.get('/hr/benefit-plans', { params: { size: 100 } }),
          api.get('/hr/benefit-enrollments', { params: { size: 100 } }),
          api.get('/hr/reimbursement-claims', { params: { size: 100 } }),
          api.get('/hr/employee-loans', { params: { size: 100 } }),
        ])
        setData((current) => ({
          ...current,
          employees: itemsOf(employeeResponse),
          benefitPlans: itemsOf(planResponse),
          enrollments: itemsOf(enrollmentResponse),
          claims: itemsOf(claimResponse),
          loans: itemsOf(loanResponse),
        }))
      } else if (target === 'learning') {
        const [employeeResponse, courseResponse, assignmentResponse, complianceResponse] = await Promise.all([
          api.get('/hr/employees', { params: { size: 200 } }),
          api.get('/hr/courses', { params: { size: 100 } }),
          api.get('/hr/course-assignments', { params: { size: 100 } }),
          api.get('/hr/learning/compliance-summary'),
        ])
        setData((current) => ({
          ...current,
          employees: itemsOf(employeeResponse),
          courses: itemsOf(courseResponse),
          assignments: itemsOf(assignmentResponse),
          compliance: complianceResponse.data,
        }))
      } else if (target === 'relations') {
        const [employeeResponse, caseResponse, actionResponse] = await Promise.all([
          api.get('/hr/employees', { params: { size: 200 } }),
          api.get('/hr/employee-cases', { params: { size: 100 } }),
          api.get('/hr/case-actions', { params: { size: 100 } }),
        ])
        setData((current) => ({
          ...current,
          employees: itemsOf(employeeResponse),
          cases: itemsOf(caseResponse),
          caseActions: itemsOf(actionResponse),
        }))
      } else if (target === 'workforce') {
        const [employeeResponse, positionResponse, headcountResponse, successionResponse, candidateResponse, benchmarkResponse] = await Promise.all([
          api.get('/hr/employees', { params: { size: 200 } }),
          api.get('/hr/positions', { params: { size: 100 } }),
          api.get('/hr/headcount-plans', { params: { size: 100 } }),
          api.get('/hr/succession-plans', { params: { size: 100 } }),
          api.get('/hr/succession-candidates', { params: { size: 100 } }),
          api.get('/hr/compensation-benchmarks', { params: { size: 100 } }),
        ])
        setData((current) => ({
          ...current,
          employees: itemsOf(employeeResponse),
          positions: itemsOf(positionResponse),
          headcountPlans: itemsOf(headcountResponse),
          successionPlans: itemsOf(successionResponse),
          successionCandidates: itemsOf(candidateResponse),
          benchmarks: itemsOf(benchmarkResponse),
        }))
      } else {
        const summaryResponse = await api.get('/hr/analytics/summary')
        setData((current) => ({ ...current, analytics: summaryResponse.data }))
      }
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load enterprise HCM data.'))
    } finally {
      if (!silent) setLoading(false)
    }
  }

  useEffect(() => {
    loadTab(tab)
  }, [tab])

  const runAction = async (path, body, title, description, payload = body) => {
    try {
      await api.post(path, payload ?? {})
      toast.success(title, description)
      await loadTab(tab, true)
    } catch (requestError) {
      toast.error(`${title} failed`, apiErrorMessage(requestError))
    }
  }

  const patchAction = async (path, body, title, description) => {
    try {
      await api.patch(path, body)
      toast.success(title, description)
      await loadTab(tab, true)
    } catch (requestError) {
      toast.error(`${title} failed`, apiErrorMessage(requestError))
    }
  }

  const openForm = (config) => {
    const values = {}
    for (const field of config.fields) {
      const provided = config.initial?.[field.name]
      if (field.type === 'checkbox') {
        values[field.name] = Boolean(provided ?? field.defaultValue ?? false)
      } else if (provided !== undefined && provided !== null) {
        values[field.name] = String(provided)
      } else {
        values[field.name] = field.defaultValue !== undefined ? String(field.defaultValue) : ''
      }
    }
    setForm({
      title: config.title,
      description: config.description,
      fields: config.fields,
      values,
      submitLabel: config.submitLabel ?? 'Save',
      size: config.size ?? 'md',
      buildPayload: config.buildPayload,
      onSubmit: config.onSubmit,
    })
  }

  const setFormValue = (name, value) => {
    setForm((current) => (current ? { ...current, values: { ...current.values, [name]: value } } : current))
  }

  const saveForm = async (event) => {
    event?.preventDefault?.()
    if (!form) return
    const payload = {}
    for (const field of form.fields) {
      const raw = form.values[field.name]
      if (field.type === 'checkbox') {
        payload[field.name] = Boolean(raw)
      } else if (raw === '' || raw === undefined || raw === null) {
        if (field.required) {
          toast.error('Missing field', `${field.label} is required.`)
          return
        }
      } else if (field.type === 'number') {
        payload[field.name] = Number(raw)
      } else {
        payload[field.name] = raw
      }
    }
    setForm((current) => (current ? { ...current, saving: true } : current))
    try {
      const body = form.buildPayload ? form.buildPayload(payload) : payload
      await form.onSubmit(body)
      setForm(null)
    } catch (requestError) {
      toast.error('Action failed', apiErrorMessage(requestError))
      setForm((current) => (current ? { ...current, saving: false } : current))
    }
  }

  const downloadExport = async (dataset) => {
    try {
      const response = await api.get('/hr/analytics/export', {
        params: { dataset },
        responseType: 'blob',
      })
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = `hr-${dataset}.csv`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 0)
      toast.success('Export ready', `hr-${dataset}.csv downloaded.`)
    } catch (requestError) {
      toast.error('Export failed', apiErrorMessage(requestError))
    }
  }

  const renderPerformance = () => {
    const cycleOptions = (data.cycles ?? []).map((cycle) => ({ value: cycle.id, label: cycle.name }))
    return (
      <div className="space-y-4">
        <SectionCard
          title="Review cycles"
          description="Launch performance reviews and move cycles through calibration."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New review cycle',
            description: 'Create a performance review cycle for the organization.',
            fields: [
              { name: 'name', label: 'Cycle name', required: true, placeholder: 'FY26 Annual Review' },
              { name: 'cycle_type', label: 'Cycle type', type: 'select', options: PERFORMANCE_CYCLE_TYPES, default: 'annual', required: true },
              { name: 'start_date', label: 'Start date', type: 'date', default: isoToday(), required: true },
              { name: 'end_date', label: 'End date', type: 'date', required: true },
              { name: 'description', label: 'Description', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/review-cycles', body)
              toast.success('Review cycle created', body.name)
              await loadTab(tab, true)
            },
          })}>New review cycle</button>}
        >
          <DataTable
            rows={data.cycles}
            empty="No review cycles created yet."
            columns={[
              { key: 'name', label: 'Cycle', render: (row) => <p className="font-semibold text-ink">{row.name}</p> },
              { key: 'cycle_type', label: 'Type' },
              { key: 'period', label: 'Period', render: (row) => `${dateLabel(row.start_date)} – ${dateLabel(row.end_date)}` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'draft' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/review-cycles/${row.id}/decision`, { action: 'activate' }, 'Review cycle activated', row.name)}>Activate</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/review-cycles/${row.id}/launch`, {}, 'Reviews launched', row.name)}>Launch reviews</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/review-cycles/${row.id}/decision`, { action: 'calibrate' }, 'Cycle in calibration', row.name)}>Calibrate</button>}
                    {['active', 'calibration'].includes(row.status) && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/review-cycles/${row.id}/decision`, { action: 'close' }, 'Review cycle closed', row.name)}>Close</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Goals & OKRs"
          description="Track employee goals, key results and completion progress."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New goal',
            description: 'Assign a goal, OKR or KRA to an employee.',
            fields: [
              { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'review_cycle_id', label: 'Review cycle', type: 'select', options: cycleOptions },
              { name: 'title', label: 'Title', required: true },
              { name: 'goal_type', label: 'Goal type', type: 'select', options: GOAL_TYPES, default: 'goal' },
              { name: 'weight', label: 'Weight (%)', type: 'number' },
              { name: 'due_date', label: 'Due date', type: 'date' },
              { name: 'description', label: 'Description', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/goals', body)
              toast.success('Goal created', body.title)
              await loadTab(tab, true)
            },
          })}>New goal</button>}
        >
          <DataTable
            rows={data.goals}
            empty="No goals configured."
            columns={[
              { key: 'title', label: 'Goal', render: (row) => <div><p className="font-semibold text-ink">{row.title}</p><p className="text-xs text-muted">{row.goal_type}</p></div> },
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'progress', label: 'Progress', render: (row) => `${row.progress}%` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => row.status !== 'cancelled' && (
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Update goal progress',
                    initial: { progress: row.progress },
                    fields: [
                      { name: 'progress', label: 'Progress (%)', type: 'number', required: true },
                      { name: 'note', label: 'Note', type: 'textarea' },
                    ],
                    submitLabel: 'Update progress',
                    onSubmit: async (body) => {
                      await api.post(`/hr/goals/${row.id}/progress`, body)
                      toast.success('Goal updated', row.title)
                      await loadTab(tab, true)
                    },
                  })}>Update</button>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Performance reviews"
          description="Self reviews, manager assessments and completion."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'Create performance review',
            fields: [
              { name: 'review_cycle_id', label: 'Review cycle', type: 'select', options: cycleOptions, required: true, placeholder: 'Select cycle' },
              { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'reviewer_id', label: 'Reviewer', type: 'select', options: employeeOptions },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/performance-reviews', body)
              toast.success('Review created', employeeName(body.employee_id))
              await loadTab(tab, true)
            },
          })}>Create review</button>}
        >
          <DataTable
            rows={data.reviews}
            empty="No performance reviews launched."
            columns={[
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'review_cycle_id', label: 'Cycle', render: (row) => (data.cycles ?? []).find((cycle) => cycle.id === row.review_cycle_id)?.name ?? row.review_cycle_id },
              { key: 'reviewer_id', label: 'Reviewer', render: (row) => row.reviewer_id ? employeeName(row.reviewer_id) : '—' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              { key: 'overall_rating', label: 'Rating', render: (row) => row.overall_rating ?? '—' },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'draft' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Submit self review',
                      fields: [
                        { name: 'self_comments', label: 'Self review comments', type: 'textarea' },
                        { name: 'overall_rating', label: 'Overall rating (0-5)', type: 'number' },
                      ],
                      submitLabel: 'Submit self review',
                      onSubmit: async (body) => {
                        await api.post(`/hr/performance-reviews/${row.id}/self-review`, body)
                        toast.success('Self review submitted')
                        await loadTab(tab, true)
                      },
                    })}>Self review</button>}
                    {['draft', 'self_submitted'].includes(row.status) && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Submit manager review',
                      fields: [
                        { name: 'manager_comments', label: 'Manager comments', type: 'textarea' },
                        { name: 'overall_rating', label: 'Overall rating (0-5)', type: 'number' },
                        { name: 'development_plan', label: 'Development plan', type: 'textarea' },
                      ],
                      submitLabel: 'Submit manager review',
                      onSubmit: async (body) => {
                        await api.post(`/hr/performance-reviews/${row.id}/manager-review`, body)
                        toast.success('Manager review submitted')
                        await loadTab(tab, true)
                      },
                    })}>Manager review</button>}
                    {row.status === 'manager_submitted' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/performance-reviews/${row.id}/complete`, {}, 'Review completed', employeeName(row.employee_id))}>Complete</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="360 feedback"
          description="Request and collect peer, manager and customer feedback."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'Request feedback',
            fields: [
              { name: 'subject_employee_id', label: 'Subject employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'reviewer_employee_id', label: 'Reviewer', type: 'select', options: employeeOptions },
              { name: 'review_cycle_id', label: 'Review cycle', type: 'select', options: cycleOptions },
              { name: 'relationship', label: 'Relationship', type: 'select', options: RELATIONSHIPS, default: 'peer' },
              { name: 'is_anonymous', label: 'Anonymous feedback', type: 'checkbox' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/feedback', body)
              toast.success('Feedback requested', employeeName(body.subject_employee_id))
              await loadTab(tab, true)
            },
          })}>Request feedback</button>}
        >
          <DataTable
            rows={data.feedback}
            empty="No feedback requests."
            columns={[
              { key: 'subject_employee_id', label: 'Subject', render: (row) => employeeName(row.subject_employee_id) },
              { key: 'reviewer_employee_id', label: 'Reviewer', render: (row) => row.reviewer_employee_id ? employeeName(row.reviewer_employee_id) : '—' },
              { key: 'relationship', label: 'Relationship' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'requested' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Submit feedback',
                      fields: [
                        { name: 'rating', label: 'Rating (0-5)', type: 'number' },
                        { name: 'comments', label: 'Comments', type: 'textarea', required: true },
                      ],
                      submitLabel: 'Submit feedback',
                      onSubmit: async (body) => {
                        await api.post(`/hr/feedback/${row.id}/submit`, body)
                        toast.success('Feedback submitted')
                        await loadTab(tab, true)
                      },
                    })}>Submit feedback</button>}
                    {row.status === 'submitted' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/feedback/${row.id}/acknowledge`, {}, 'Feedback acknowledged')}>Acknowledge</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>
      </div>
    )
  }

  const renderBenefits = () => {
    const planOptions = (data.benefitPlans ?? []).filter((plan) => plan.status === 'active').map((plan) => ({ value: plan.id, label: `${plan.code} — ${plan.name}` }))
    return (
      <div className="space-y-4">
        <SectionCard
          title="Benefit plans"
          description="Manage health, insurance, retirement and wellness plans."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New benefit plan',
            fields: [
              { name: 'code', label: 'Plan code', required: true },
              { name: 'name', label: 'Plan name', required: true },
              { name: 'plan_type', label: 'Plan type', type: 'select', options: PLAN_TYPES, default: 'health_insurance' },
              { name: 'provider', label: 'Provider' },
              { name: 'coverage_amount', label: 'Coverage amount', type: 'number' },
              { name: 'employer_contribution', label: 'Employer contribution', type: 'number', default: 0 },
              { name: 'employee_contribution', label: 'Employee contribution', type: 'number', default: 0 },
              { name: 'effective_from', label: 'Effective from', type: 'date' },
              { name: 'effective_to', label: 'Effective to', type: 'date' },
              { name: 'status', label: 'Status', type: 'select', options: [
                { value: 'draft', label: 'Draft' },
                { value: 'active', label: 'Active' },
                { value: 'retired', label: 'Retired' },
              ], default: 'active' },
              { name: 'description', label: 'Description', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/benefit-plans', body)
              toast.success('Benefit plan created', body.name)
              await loadTab(tab, true)
            },
          })}>New benefit plan</button>}
        >
          <DataTable
            rows={data.benefitPlans}
            empty="No benefit plans configured."
            columns={[
              { key: 'name', label: 'Plan', render: (row) => <div><p className="font-semibold text-ink">{row.name}</p><p className="text-xs text-muted">{row.code}</p></div> },
              { key: 'plan_type', label: 'Type' },
              { key: 'coverage_amount', label: 'Coverage' },
              { key: 'contributions', label: 'Contribution', render: (row) => `Employer ${row.employer_contribution} / Employee ${row.employee_contribution}` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'draft' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => patchAction(`/hr/benefit-plans/${row.id}`, { status: 'active' }, 'Plan activated', row.name)}>Activate</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => patchAction(`/hr/benefit-plans/${row.id}`, { status: 'retired' }, 'Plan retired', row.name)}>Retire</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Enrollments"
          description="Employee benefit elections awaiting approval or active coverage."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'Enroll employee',
            fields: [
              { name: 'plan_id', label: 'Benefit plan', type: 'select', options: planOptions, required: true, placeholder: 'Select active plan' },
              { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'coverage_start', label: 'Coverage start', type: 'date', default: isoToday() },
              { name: 'coverage_end', label: 'Coverage end', type: 'date' },
              { name: 'notes', label: 'Notes', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/benefit-enrollments', body)
              toast.success('Enrollment submitted', employeeName(body.employee_id))
              await loadTab(tab, true)
            },
          })}>Enroll employee</button>}
        >
          <DataTable
            rows={data.enrollments}
            empty="No benefit enrollments."
            columns={[
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'plan_id', label: 'Plan', render: (row) => (data.benefitPlans ?? []).find((plan) => plan.id === row.plan_id)?.name ?? row.plan_id },
              { key: 'coverage', label: 'Coverage', render: (row) => `${dateLabel(row.coverage_start)} – ${row.coverage_end ? dateLabel(row.coverage_end) : 'Open'}` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'pending' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/benefit-enrollments/${row.id}/decision`, { action: 'approve' }, 'Enrollment approved')}>Approve</button>}
                    {row.status === 'pending' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/benefit-enrollments/${row.id}/decision`, { action: 'reject' }, 'Enrollment rejected')}>Reject</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/benefit-enrollments/${row.id}/decision`, { action: 'terminate' }, 'Enrollment terminated')}>Terminate</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Reimbursement claims"
          description="Submit, review, approve and pay employee expense claims."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New reimbursement claim',
            fields: [
              { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'claim_type', label: 'Claim type', type: 'select', options: CLAIM_TYPES, default: 'travel' },
              { name: 'amount', label: 'Amount', type: 'number', required: true },
              { name: 'expense_date', label: 'Expense date', type: 'date', default: isoToday(), required: true },
              { name: 'description', label: 'Description', type: 'textarea' },
              { name: 'submit', label: 'Submit immediately', type: 'checkbox' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/reimbursement-claims', body)
              toast.success('Claim created', employeeName(body.employee_id))
              await loadTab(tab, true)
            },
          })}>New claim</button>}
        >
          <DataTable
            rows={data.claims}
            empty="No reimbursement claims."
            columns={[
              { key: 'number', label: 'Claim', render: (row) => <div><p className="font-semibold text-ink">{row.claim_type}</p><p className="text-xs text-muted">{row.number}</p></div> },
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'amount', label: 'Amount', render: (row) => row.amount },
              { key: 'expense_date', label: 'Expense date', render: (row) => dateLabel(row.expense_date) },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'draft' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/reimbursement-claims/${row.id}/submit`, {}, 'Claim submitted', row.number)}>Submit</button>}
                    {row.status === 'submitted' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/reimbursement-claims/${row.id}/decision`, { action: 'approve' }, 'Claim approved', row.number)}>Approve</button>}
                    {row.status === 'submitted' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Reject claim',
                      fields: [{ name: 'reason', label: 'Rejection reason', type: 'textarea', required: true }],
                      submitLabel: 'Reject claim',
                      onSubmit: async (body) => {
                        await api.post(`/hr/reimbursement-claims/${row.id}/decision`, { action: 'reject', reason: body.reason })
                        toast.success('Claim rejected', row.number)
                        await loadTab(tab, true)
                      },
                    })}>Reject</button>}
                    {row.status === 'approved' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Pay reimbursement claim',
                      fields: [{ name: 'payment_reference', label: 'Payment reference', required: true }],
                      submitLabel: 'Mark paid',
                      onSubmit: async (body) => {
                        await api.post(`/hr/reimbursement-claims/${row.id}/pay`, body)
                        toast.success('Claim paid', row.number)
                        await loadTab(tab, true)
                      },
                    })}>Pay</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Employee loans & advances"
          description="Approve, disburse, track repayments and close employee loans."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New employee loan',
            fields: [
              { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
              { name: 'loan_type', label: 'Loan type', type: 'select', options: LOAN_TYPES, default: 'advance' },
              { name: 'principal', label: 'Principal amount', type: 'number', required: true },
              { name: 'installment_count', label: 'Installments', type: 'number', default: 1 },
              { name: 'purpose', label: 'Purpose', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/employee-loans', body)
              toast.success('Loan request created', employeeName(body.employee_id))
              await loadTab(tab, true)
            },
          })}>New loan</button>}
        >
          <DataTable
            rows={data.loans}
            empty="No employee loans."
            columns={[
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'loan_type', label: 'Type' },
              { key: 'principal', label: 'Principal' },
              { key: 'repaid_amount', label: 'Repaid' },
              { key: 'installment_amount', label: 'Installment', render: (row) => `${row.installment_amount ?? '—'} × ${row.installment_count}` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status === 'requested' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/employee-loans/${row.id}/decision`, { action: 'approve' }, 'Loan approved')}>Approve</button>}
                    {row.status === 'requested' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/employee-loans/${row.id}/decision`, { action: 'reject' }, 'Loan rejected')}>Reject</button>}
                    {row.status === 'approved' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/employee-loans/${row.id}/decision`, { action: 'disburse' }, 'Loan disbursed')}>Disburse</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Record loan repayment',
                      fields: [
                        { name: 'amount', label: 'Repayment amount', type: 'number', required: true },
                        { name: 'payment_reference', label: 'Payment reference' },
                      ],
                      submitLabel: 'Record repayment',
                      onSubmit: async (body) => {
                        await api.post(`/hr/employee-loans/${row.id}/repayment`, body)
                        toast.success('Repayment recorded')
                        await loadTab(tab, true)
                      },
                    })}>Repayment</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/employee-loans/${row.id}/decision`, { action: 'close' }, 'Loan closed')}>Close</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>
      </div>
    )
  }

  const renderLearning = () => {
    const publishedCourses = (data.courses ?? []).filter((course) => course.status === 'published').map((course) => ({ value: course.id, label: `${course.code} — ${course.title}` }))
    const compliance = data.compliance
    return (
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <SummaryTile label="Mandatory courses" value={compliance?.mandatory_courses ?? 0} />
          <SummaryTile label="Assignments" value={compliance?.assigned ?? 0} />
          <SummaryTile label="Completion rate" value={`${compliance?.completion_rate ?? 0}%`} hint={`${compliance?.completed ?? 0} completed`} />
        </div>
        <SectionCard
          title="Courses & compliance"
          description="Publish learning content and assign mandatory compliance training."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New course',
            fields: [
              { name: 'code', label: 'Course code', required: true },
              { name: 'title', label: 'Course title', required: true },
              { name: 'course_type', label: 'Delivery type', type: 'select', options: COURSE_TYPES, default: 'self_paced' },
              { name: 'category', label: 'Category' },
              { name: 'duration_hours', label: 'Duration (hours)', type: 'number' },
              { name: 'validity_months', label: 'Validity (months)', type: 'number' },
              { name: 'content_url', label: 'Content URL' },
              { name: 'mandatory', label: 'Mandatory compliance course', type: 'checkbox' },
              { name: 'status', label: 'Status', type: 'select', options: COURSE_STATUSES, default: 'published' },
              { name: 'description', label: 'Description', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/courses', body)
              toast.success('Course created', body.title)
              await loadTab(tab, true)
            },
          })}>New course</button>}
        >
          <DataTable
            rows={data.courses}
            empty="No courses created yet."
            columns={[
              { key: 'title', label: 'Course', render: (row) => <div><p className="font-semibold text-ink">{row.title}</p><p className="text-xs text-muted">{row.code}</p></div> },
              { key: 'course_type', label: 'Type' },
              { key: 'mandatory', label: 'Mandatory', render: (row) => row.mandatory ? 'Yes' : 'No' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => row.status === 'published' && (
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Assign course',
                    initial: { course_id: row.id },
                    fields: [
                      { name: 'course_id', label: 'Course', type: 'select', options: publishedCourses, required: true, placeholder: 'Select course' },
                      { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
                      { name: 'due_date', label: 'Due date', type: 'date' },
                      { name: 'notes', label: 'Notes', type: 'textarea' },
                    ],
                    buildPayload: (values) => ({
                      course_id: values.course_id,
                      employee_ids: [values.employee_id],
                      due_date: values.due_date,
                      notes: values.notes,
                    }),
                    submitLabel: 'Assign course',
                    onSubmit: async (body) => {
                      await api.post('/hr/course-assignments', body)
                      toast.success('Course assigned', row.title)
                      await loadTab(tab, true)
                    },
                  })}>Assign</button>
                ),
              },
            ]}
          />
        </SectionCard>
        <SectionCard title="Learning assignments" description="Track completion, scores and certificate validity.">
          <DataTable
            rows={data.assignments}
            empty="No learning assignments."
            columns={[
              { key: 'course_id', label: 'Course', render: (row) => (data.courses ?? []).find((course) => course.id === row.course_id)?.title ?? row.course_id },
              { key: 'employee_id', label: 'Employee', render: (row) => employeeName(row.employee_id) },
              { key: 'progress', label: 'Progress', render: (row) => `${row.progress}%` },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              { key: 'due_date', label: 'Due date', render: (row) => dateLabel(row.due_date) },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => row.status !== 'cancelled' && (
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Update course progress',
                    initial: { progress: row.progress },
                    fields: [
                      { name: 'progress', label: 'Progress (%)', type: 'number', required: true },
                      { name: 'score', label: 'Score', type: 'number' },
                      { name: 'certificate_reference', label: 'Certificate reference' },
                      { name: 'certified_until', label: 'Certified until', type: 'date' },
                      { name: 'complete', label: 'Mark completed', type: 'checkbox' },
                    ],
                    submitLabel: 'Save progress',
                    onSubmit: async (body) => {
                      await api.post(`/hr/course-assignments/${row.id}/progress`, body)
                      toast.success('Learning progress updated')
                      await loadTab(tab, true)
                    },
                  })}>Update</button>
                ),
              },
            ]}
          />
        </SectionCard>
        <SectionCard title="Compliance summary" description="Mandatory course completion and overdue assignments.">
          <DataTable
            rows={compliance?.items}
            empty="No mandatory courses published."
            columns={[
              { key: 'title', label: 'Course', render: (row) => <div><p className="font-semibold text-ink">{row.title}</p><p className="text-xs text-muted">{row.code}</p></div> },
              { key: 'assigned', label: 'Assigned' },
              { key: 'completed', label: 'Completed' },
              { key: 'overdue', label: 'Overdue' },
              { key: 'completion_rate', label: 'Completion', render: (row) => `${row.completion_rate}%` },
            ]}
          />
        </SectionCard>
      </div>
    )
  }

  const renderRelations = () => (
    <div className="space-y-4">
      <SectionCard
        title="Employee cases & POSH"
        description="Confidential grievance, POSH, disciplinary and investigation case management."
        action={<button type="button" className="btn-primary" onClick={() => openForm({
          title: 'New employee case',
          fields: [
            { name: 'case_type', label: 'Case type', type: 'select', options: CASE_TYPES, default: 'grievance' },
            { name: 'title', label: 'Title', required: true },
            { name: 'description', label: 'Description', type: 'textarea' },
            { name: 'confidentiality', label: 'Confidentiality', type: 'select', options: CONFIDENTIALITY_OPTIONS, default: 'standard' },
            { name: 'priority', label: 'Priority', type: 'select', options: PRIORITY_OPTIONS, default: 'normal' },
            { name: 'due_date', label: 'Due date', type: 'date' },
          ],
          onSubmit: async (body) => {
            await api.post('/hr/employee-cases', body)
            toast.success('Case created', body.title)
            await loadTab(tab, true)
          },
        })}>New case</button>}
      >
        <DataTable
          rows={data.cases}
          empty="No employee relations cases."
          columns={[
            { key: 'title', label: 'Case', render: (row) => <div><p className="font-semibold text-ink">{row.title}</p><p className="text-xs text-muted">{row.number} · {row.case_type}</p></div> },
            { key: 'priority', label: 'Priority' },
            { key: 'confidentiality', label: 'Confidentiality' },
            { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
            {
              key: 'actions',
              label: 'Actions',
              render: (row) => row.status !== 'closed' && (
                <div className="flex flex-wrap gap-1.5">
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Add case action',
                    fields: [
                      { name: 'action_type', label: 'Action type', type: 'select', options: ['interview', 'evidence', 'hearing', 'notice', 'note'], required: true },
                      { name: 'notes', label: 'Notes', type: 'textarea', required: true },
                      { name: 'outcome', label: 'Outcome', type: 'textarea' },
                    ],
                    submitLabel: 'Add action',
                    onSubmit: async (body) => {
                      await api.post(`/hr/employee-cases/${row.id}/actions`, body)
                      toast.success('Case action recorded', row.number)
                      await loadTab(tab, true)
                    },
                  })}>Add action</button>
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Update case priority',
                    initial: { priority: row.priority },
                    fields: [{ name: 'priority', label: 'Priority', type: 'select', options: PRIORITY_OPTIONS, required: true }],
                    submitLabel: 'Update priority',
                    onSubmit: async (body) => {
                      await api.post(`/hr/employee-cases/${row.id}/assign`, body)
                      toast.success('Case updated', row.number)
                      await loadTab(tab, true)
                    },
                  })}>Priority</button>
                  <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Resolve or close case',
                    fields: [
                      { name: 'status', label: 'Resolution status', type: 'select', options: CASE_STATUS_OPTIONS, default: 'resolved', required: true },
                      { name: 'findings', label: 'Findings', type: 'textarea' },
                      { name: 'resolution', label: 'Resolution', type: 'textarea' },
                    ],
                    submitLabel: 'Close case',
                    onSubmit: async (body) => {
                      await api.post(`/hr/employee-cases/${row.id}/close`, body)
                      toast.success('Case updated', row.number)
                      await loadTab(tab, true)
                    },
                  })}>Close</button>
                </div>
              ),
            },
          ]}
        />
      </SectionCard>
      <SectionCard title="Case action history" description="Audit trail of investigation activity.">
        <DataTable
          rows={data.caseActions}
          empty="No case actions recorded."
          columns={[
            { key: 'case_id', label: 'Case', render: (row) => (data.cases ?? []).find((item) => item.id === row.case_id)?.number ?? row.case_id },
            { key: 'action_type', label: 'Action' },
            { key: 'notes', label: 'Notes' },
            { key: 'outcome', label: 'Outcome', render: (row) => row.outcome || '—' },
            { key: 'action_date', label: 'Date', render: (row) => dateLabel(row.action_date) },
          ]}
        />
      </SectionCard>
    </div>
  )

  const renderWorkforce = () => {
    const planOptions = (data.successionPlans ?? []).map((plan) => ({ value: plan.id, label: `${plan.position_code || 'Position'} — ${plan.status}` }))
    return (
      <div className="space-y-4">
        <SectionCard
          title="Headcount plans"
          description="Financial-year workforce plans with approval and budget controls."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New headcount plan',
            fields: [
              { name: 'title', label: 'Plan title', required: true },
              { name: 'financial_year', label: 'Financial year', required: true, placeholder: '2026-27' },
              { name: 'position_code', label: 'Position code' },
              { name: 'planned_headcount', label: 'Planned headcount', type: 'number', default: 0 },
              { name: 'current_headcount', label: 'Current headcount', type: 'number', default: 0 },
              { name: 'budget_amount', label: 'Budget amount', type: 'number' },
              { name: 'notes', label: 'Notes', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/headcount-plans', body)
              toast.success('Headcount plan created', body.title)
              await loadTab(tab, true)
            },
          })}>New headcount plan</button>}
        >
          <DataTable
            rows={data.headcountPlans}
            empty="No headcount plans."
            columns={[
              { key: 'title', label: 'Plan', render: (row) => <div><p className="font-semibold text-ink">{row.title}</p><p className="text-xs text-muted">{row.financial_year}</p></div> },
              { key: 'planned_headcount', label: 'Planned / current', render: (row) => `${row.planned_headcount} / ${row.current_headcount}` },
              { key: 'budget_amount', label: 'Budget' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {['draft', 'approved'].includes(row.status) && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Edit headcount plan',
                      initial: row,
                      fields: [
                        { name: 'title', label: 'Plan title', required: true },
                        { name: 'financial_year', label: 'Financial year', required: true },
                        { name: 'planned_headcount', label: 'Planned headcount', type: 'number' },
                        { name: 'current_headcount', label: 'Current headcount', type: 'number' },
                        { name: 'budget_amount', label: 'Budget amount', type: 'number' },
                        { name: 'notes', label: 'Notes', type: 'textarea' },
                      ],
                      submitLabel: 'Save changes',
                      onSubmit: async (body) => {
                        await api.patch(`/hr/headcount-plans/${row.id}`, body)
                        toast.success('Headcount plan updated', body.title)
                        await loadTab(tab, true)
                      },
                    })}>Edit</button>}
                    {row.status === 'draft' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/headcount-plans/${row.id}/decision`, { action: 'approve' }, 'Headcount plan approved', row.title)}>Approve</button>}
                    {row.status === 'approved' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/headcount-plans/${row.id}/decision`, { action: 'activate' }, 'Headcount plan activated', row.title)}>Activate</button>}
                    {['approved', 'active'].includes(row.status) && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/headcount-plans/${row.id}/decision`, { action: 'close' }, 'Headcount plan closed', row.title)}>Close</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Succession plans"
          description="Critical role bench strength and readiness pipeline."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New succession plan',
            fields: [
              { name: 'position_code', label: 'Position code', required: true },
              { name: 'incumbent_employee_id', label: 'Incumbent', type: 'select', options: employeeOptions },
              { name: 'criticality', label: 'Criticality', type: 'select', options: CRITICALITY_OPTIONS, default: 'medium' },
              { name: 'notes', label: 'Notes', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/succession-plans', body)
              toast.success('Succession plan created', body.position_code)
              await loadTab(tab, true)
            },
          })}>New succession plan</button>}
        >
          <DataTable
            rows={data.successionPlans}
            empty="No succession plans."
            columns={[
              { key: 'position_code', label: 'Position', render: (row) => <div><p className="font-semibold text-ink">{row.position_code || '—'}</p><p className="text-xs text-muted">Incumbent: {row.incumbent_employee_id ? employeeName(row.incumbent_employee_id) : '—'}</p></div> },
              { key: 'criticality', label: 'Criticality' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <div className="flex flex-wrap gap-1.5">
                    {row.status !== 'closed' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                      title: 'Add succession candidate',
                      initial: { plan_id: row.id },
                      fields: [
                        { name: 'plan_id', label: 'Succession plan', type: 'select', options: planOptions, required: true, placeholder: 'Select plan' },
                        { name: 'employee_id', label: 'Employee', type: 'select', options: employeeOptions, required: true, placeholder: 'Select employee' },
                        { name: 'readiness', label: 'Readiness', type: 'select', options: READINESS_OPTIONS, default: '1_year' },
                        { name: 'rating', label: 'Rating (0-5)', type: 'number' },
                        { name: 'development_notes', label: 'Development notes', type: 'textarea' },
                      ],
                      submitLabel: 'Add candidate',
                      onSubmit: async (body) => {
                        const { plan_id: planId, ...rest } = body
                        await api.post(`/hr/succession-plans/${planId}/candidates`, rest)
                        toast.success('Candidate added', employeeName(rest.employee_id))
                        await loadTab(tab, true)
                      },
                    })}>Add candidate</button>}
                    {row.status === 'draft' && <button type="button" className="btn-primary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/succession-plans/${row.id}/decision`, { action: 'activate' }, 'Succession plan activated', row.position_code)}>Activate</button>}
                    {row.status === 'active' && <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => runAction(`/hr/succession-plans/${row.id}/decision`, { action: 'close' }, 'Succession plan closed', row.position_code)}>Close</button>}
                  </div>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard title="Succession candidates" description="Candidate readiness and development plans.">
          <DataTable
            rows={data.successionCandidates}
            empty="No succession candidates."
            columns={[
              { key: 'employee_id', label: 'Candidate', render: (row) => employeeName(row.employee_id) },
              { key: 'plan_id', label: 'Plan', render: (row) => {
                const plan = (data.successionPlans ?? []).find((item) => item.id === row.plan_id)
                return plan ? `${plan.position_code || 'Position'} (${plan.status})` : row.plan_id
              } },
              { key: 'readiness', label: 'Readiness' },
              { key: 'rating', label: 'Rating', render: (row) => row.rating ?? '—' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
              {
                key: 'actions',
                label: 'Actions',
                render: (row) => (
                  <button type="button" className="btn-secondary px-2.5 py-1.5 text-xs" onClick={() => openForm({
                    title: 'Update succession candidate',
                    initial: { readiness: row.readiness, rating: row.rating, development_notes: row.development_notes, status: row.status },
                    fields: [
                      { name: 'readiness', label: 'Readiness', type: 'select', options: READINESS_OPTIONS },
                      { name: 'rating', label: 'Rating (0-5)', type: 'number' },
                      { name: 'development_notes', label: 'Development notes', type: 'textarea' },
                      { name: 'status', label: 'Status', type: 'select', options: [{ value: 'active', label: 'Active' }, { value: 'withdrawn', label: 'Withdrawn' }] },
                    ],
                    submitLabel: 'Save candidate',
                    onSubmit: async (body) => {
                      await api.patch(`/hr/succession-candidates/${row.id}`, body)
                      toast.success('Candidate updated')
                      await loadTab(tab, true)
                    },
                  })}>Update</button>
                ),
              },
            ]}
          />
        </SectionCard>

        <SectionCard
          title="Compensation benchmarks"
          description="Market pay percentiles and employee compa-ratio analysis."
          action={<button type="button" className="btn-primary" onClick={() => openForm({
            title: 'New compensation benchmark',
            fields: [
              { name: 'job_family', label: 'Job family', required: true },
              { name: 'grade', label: 'Grade' },
              { name: 'location', label: 'Location' },
              { name: 'source', label: 'Survey source' },
              { name: 'currency', label: 'Currency', default: 'INR' },
              { name: 'p25', label: 'P25', type: 'number' },
              { name: 'p50', label: 'P50', type: 'number' },
              { name: 'p75', label: 'P75', type: 'number' },
              { name: 'p90', label: 'P90', type: 'number' },
              { name: 'effective_date', label: 'Effective date', type: 'date', default: isoToday() },
              { name: 'status', label: 'Status', type: 'select', options: BENCHMARK_STATUSES, default: 'active' },
              { name: 'notes', label: 'Notes', type: 'textarea' },
            ],
            onSubmit: async (body) => {
              await api.post('/hr/compensation-benchmarks', body)
              toast.success('Compensation benchmark created', body.job_family)
              await loadTab(tab, true)
            },
          })}>New benchmark</button>}
        >
          <div className="flex flex-wrap items-end gap-3 border-b border-line px-5 py-4">
            <label className="text-xs font-semibold text-ink-soft">Analyze employee
              <select className="input mt-1.5 min-w-64" value={analysisEmployeeId} onChange={(event) => setAnalysisEmployeeId(event.target.value)}>
                <option value="">Select employee</option>
                {employeeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
              </select>
            </label>
            <button type="button" className="btn-primary" disabled={!analysisEmployeeId} onClick={async () => {
              try {
                const response = await api.get('/hr/compensation/benchmarks/analysis', { params: { employee_id: analysisEmployeeId } })
                setAnalysis(response.data)
              } catch (requestError) {
                toast.error('Analysis failed', apiErrorMessage(requestError))
              }
            }}>Analyze compensation</button>
          </div>
          {analysis && (
            <div className="grid gap-3 border-b border-line bg-surface-2 px-5 py-4 sm:grid-cols-3">
              <SummaryTile label="Employee" value={analysis.employee_code} hint={analysis.grade || '—'} />
              <SummaryTile label="Compa ratio" value={analysis.compa_ratio ?? '—'} hint={analysis.assessment} />
              <SummaryTile label="Benchmark P50" value={analysis.benchmark?.p50 ?? '—'} hint={analysis.benchmark ? `${analysis.benchmark.job_family} · ${analysis.benchmark.location || '—'}` : 'No benchmark'} />
            </div>
          )}
          <DataTable
            rows={data.benchmarks}
            empty="No compensation benchmarks."
            columns={[
              { key: 'job_family', label: 'Job family' },
              { key: 'grade', label: 'Grade' },
              { key: 'location', label: 'Location' },
              { key: 'p50', label: 'P50' },
              { key: 'p75', label: 'P75' },
              { key: 'status', label: 'Status', render: (row) => <Badge>{row.status}</Badge> },
            ]}
          />
        </SectionCard>
      </div>
    )
  }

  const renderAnalytics = () => {
    const analytics = data.analytics
    if (!analytics) return <EmptyState icon={BarChart3} title="No analytics data" description="Analytics summary will appear once HCM records exist." />
    return (
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <SummaryTile label="Active employees" value={analytics.workforce?.active_employees ?? 0} hint={`${analytics.workforce?.total_employees ?? 0} total`} />
          <SummaryTile label="Active goals" value={analytics.workforce?.active_goals ?? 0} hint={`Avg progress ${analytics.workforce?.avg_goal_progress ?? 0}%`} />
          <SummaryTile label="Review completion" value={`${analytics.performance?.completion_rate ?? 0}%`} hint={`${analytics.performance?.total_reviews ?? 0} reviews`} />
          <SummaryTile label="Learning completion" value={`${analytics.learning?.completion_rate ?? 0}%`} hint={`${analytics.learning?.completed_assignments ?? 0} completed`} />
          <SummaryTile label="Benefit enrollments" value={analytics.benefits?.active_enrollments ?? 0} hint={`${analytics.benefits?.active_plans ?? 0} active plans`} />
          <SummaryTile label="Pending claims" value={analytics.benefits?.pending_claims ?? 0} hint={`Amount ${analytics.benefits?.pending_claim_amount ?? 0}`} />
          <SummaryTile label="Open cases" value={analytics.employee_relations?.open_cases ?? 0} />
          <SummaryTile label="Ready-now successors" value={analytics.workforce_planning?.ready_now_candidates ?? 0} hint={`${analytics.workforce_planning?.active_succession_plans ?? 0} active plans`} />
        </div>
        <SectionCard title="CSV warehouse exports" description="Download HR analytics datasets for reporting and BI.">
          <div className="flex flex-wrap gap-2 p-5">
            {EXPORTS.map((item) => (
              <button key={item.dataset} type="button" className="btn-secondary" onClick={() => downloadExport(item.dataset)}>
                <Download size={15} />{item.label} CSV
              </button>
            ))}
          </div>
        </SectionCard>
        <SectionCard title="People analytics detail" description="Live HCM operational summary.">
          <pre className="max-h-[420px] overflow-auto bg-surface-2 p-4 text-xs text-ink-soft">{JSON.stringify(analytics, null, 2)}</pre>
        </SectionCard>
      </div>
    )
  }

  return (
    <div>
      <PageHeader
        eyebrow="People"
        title="Enterprise HCM"
        description="Performance, benefits, learning, employee relations, workforce planning, compensation and people analytics in one workspace."
        actions={<button type="button" className="btn-secondary" onClick={() => loadTab(tab)}><RefreshCw size={15} />Refresh</button>}
      />
      <div className="mb-4 flex flex-wrap gap-2">
        {TABS.map((item) => {
          const Icon = item.icon
          return (
            <button key={item.id} type="button" className={tab === item.id ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(item.id)}>
              <Icon size={15} />{item.label}
            </button>
          )
        })}
      </div>
      {error && <div className="alert-error mb-4">{error}</div>}
      {loading ? (
        <div className="card p-12 text-center"><Spinner className="mx-auto h-6 w-6" /></div>
      ) : (
        <>
          {tab === 'performance' && renderPerformance()}
          {tab === 'benefits' && renderBenefits()}
          {tab === 'learning' && renderLearning()}
          {tab === 'relations' && renderRelations()}
          {tab === 'workforce' && renderWorkforce()}
          {tab === 'analytics' && renderAnalytics()}
        </>
      )}
      <Modal
        open={Boolean(form)}
        onClose={() => !form?.saving && setForm(null)}
        title={form?.title}
        description={form?.description}
        size={form?.size}
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setForm(null)} disabled={form?.saving}>Cancel</button>
            <button type="button" className="btn-primary" onClick={saveForm} disabled={form?.saving}>
              {form?.saving && <Spinner className="h-4 w-4" />}
              {form?.submitLabel ?? 'Save'}
            </button>
          </>
        )}
      >
        <form className="grid gap-4 sm:grid-cols-2" onSubmit={saveForm}>
          {(form?.fields ?? []).map((field) => (
            <div key={field.name} className={field.type === 'textarea' ? 'sm:col-span-2' : ''}>
              <FieldInput field={field} value={form.values[field.name]} onChange={(value) => setFormValue(field.name, value)} />
            </div>
          ))}
          <button type="submit" className="hidden" aria-hidden="true" tabIndex={-1}>Submit</button>
        </form>
      </Modal>
    </div>
  )
}
