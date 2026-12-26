import { useEffect, useState } from 'react'
import {
  BadgeCheck,
  BriefcaseBusiness,
  CalendarCheck,
  CalendarDays,
  ClipboardList,
  Download,
  FileText,
  RefreshCw,
  ShieldCheck,
  UserRound,
  Wallet,
  XCircle,
} from 'lucide-react'
import ResourcePage from '../../components/ResourcePage'
import { EmptyState, Modal, PageHeader, Spinner } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { Money, Primary, Qty, Ref, Status, TypeBadge } from '../../components/cells'
import { dateLabel } from '../../lib/format'
import { useAuth } from '../../store/auth'
import { toast } from '../../store/toast'

const LEAVE_TYPES = ['casual', 'sick', 'earned', 'unpaid', 'maternity', 'paternity']
const isoToday = () => new Date().toISOString().slice(0, 10)
const isoDateTimeLocal = () => new Date(Date.now() + 86400000).toISOString().slice(0, 16)

async function downloadFile(path, fallbackName) {
  try {
    const response = await api.get(path, { responseType: 'blob' })
    const url = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    const disposition = response.headers?.['content-disposition'] ?? ''
    const match = String(disposition).match(/filename="?([^";]+)"?/i)
    link.download = match?.[1] ?? fallbackName
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (error) {
    toast.error('Download failed', apiErrorMessage(error))
  }
}

function JsonView({ value }) {
  return (
    <pre className="max-h-[420px] overflow-auto rounded-xl bg-surface-2 p-4 text-xs text-ink-soft">
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}

function SimpleTable({ columns, rows, empty = 'No records found.' }) {
  if (!rows.length) return <div className="card p-8 text-center text-sm text-muted">{empty}</div>
  return (
    <div className="card overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft">
            {columns.map((column) => <th key={column.key} className="px-4 py-3">{column.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-b border-line/60 last:border-0">
              {columns.map((column) => <td key={column.key} className="px-4 py-3">{column.render ? column.render(row) : row[column.key] ?? '—'}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function EssPage() {
  const can = useAuth((state) => state.can)
  const [profile, setProfile] = useState(null)
  const [payslips, setPayslips] = useState([])
  const [balances, setBalances] = useState([])
  const [leaves, setLeaves] = useState([])
  const [attendance, setAttendance] = useState([])
  const [tab, setTab] = useState('profile')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [profileForm, setProfileForm] = useState({})
  const [saving, setSaving] = useState(false)
  const [leaveOpen, setLeaveOpen] = useState(false)
  const [leaveForm, setLeaveForm] = useState({ leave_type: 'casual', start_date: isoToday(), end_date: isoToday(), reason: '' })
  const [detail, setDetail] = useState(null)
  const [form16Year, setForm16Year] = useState('2026-27')
  const [form16, setForm16] = useState(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const profileResponse = await api.get('/hr/ess/me')
      const me = profileResponse.data
      if (!me) {
        setProfile(null)
        setPayslips([])
        setBalances([])
        setLeaves([])
        setAttendance([])
        return
      }
      setProfile(me)
      setProfileForm({
        phone: me.phone ?? '',
        address: me.address ?? '',
        emergency_contact_name: me.emergency_contact_name ?? '',
        emergency_contact_phone: me.emergency_contact_phone ?? '',
        marital_status: me.marital_status ?? '',
        blood_group: me.blood_group ?? '',
        nationality: me.nationality ?? '',
      })
      const [payResponse, balanceResponse, leaveResponse, attendanceResponse] = await Promise.all([
        api.get('/hr/ess/payslips', { params: { size: 100 } }),
        api.get('/hr/ess/leave-balances', { params: { size: 100 } }),
        api.get('/hr/ess/leave-requests', { params: { size: 100 } }),
        api.get('/hr/ess/attendance', { params: { size: 100 } }),
      ])
      setPayslips(payResponse.data.items ?? [])
      setBalances(balanceResponse.data.items ?? [])
      setLeaves(leaveResponse.data.items ?? [])
      setAttendance(attendanceResponse.data.items ?? [])
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load your self-service workspace.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  const saveProfile = async () => {
    setSaving(true)
    try {
      const response = await api.patch('/hr/ess/me', profileForm)
      setProfile(response.data)
      toast.success('Profile updated', 'Your contact details were saved.')
    } catch (requestError) {
      toast.error('Could not update profile', apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const submitLeave = async () => {
    setSaving(true)
    try {
      await api.post('/hr/ess/leave-requests', {
        employee_id: profile.id,
        leave_type: leaveForm.leave_type,
        start_date: leaveForm.start_date,
        end_date: leaveForm.end_date,
        reason: leaveForm.reason,
        status: 'pending',
      })
      toast.success('Leave requested', 'Your request was sent to your manager for approval.')
      setLeaveOpen(false)
      await load()
    } catch (requestError) {
      toast.error('Could not submit leave', apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const cancelLeave = async (row) => {
    const reason = window.prompt('Reason for cancelling leave:')
    if (!reason) return
    try {
      await api.post(`/hr/ess/leave-requests/${row.id}/cancel`, { reason })
      toast.success('Leave cancelled', 'The request was cancelled.')
      await load()
    } catch (requestError) {
      toast.error('Could not cancel leave', apiErrorMessage(requestError))
    }
  }

  const loadForm16 = async () => {
    try {
      const response = await api.get(`/hr/ess/form16/${form16Year}`)
      setForm16(response.data)
    } catch (requestError) {
      toast.error('Could not load Form 16 summary', apiErrorMessage(requestError))
    }
  }

  const showPayslip = async (row) => {
    try {
      const response = await api.get(`/hr/ess/payslips/${row.id}`)
      setDetail(response.data)
    } catch (requestError) {
      toast.error('Could not load payslip', apiErrorMessage(requestError))
    }
  }

  if (!can('hr.ess.use')) {
    return <EmptyState icon={UserRound} title="Self-service access required" description="Ask an administrator for the hr.ess.use permission." />
  }
  if (loading) return <div className="card p-10 text-center"><Spinner className="mx-auto h-6 w-6" /></div>
  if (error || !profile) {
    return <EmptyState icon={UserRound} title="Self-service unavailable" description={error || 'Your login is not linked to an employee record.'} />
  }

  const tabs = [
    { id: 'profile', label: 'My profile' },
    { id: 'payslips', label: 'Payslips' },
    { id: 'leave', label: 'Leave' },
    { id: 'attendance', label: 'Attendance' },
    { id: 'tax', label: 'Tax summary' },
  ]

  return (
    <>
      <PageHeader
        eyebrow="Self-service"
        title={`Welcome, ${profile.first_name}`}
        description={`${profile.employee_code} · ${profile.designation || 'Employee'} · ${profile.department_id ? 'Department assigned' : 'No department'}`}
        actions={<button type="button" className="btn-secondary" onClick={load}><RefreshCw size={15} />Refresh</button>}
      />
      <div className="mb-4 flex flex-wrap gap-2">
        {tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(item.id)}>{item.label}</button>)}
      </div>
      {tab === 'profile' && (
        <div className="card max-w-4xl p-5">
          <div className="mb-4 grid gap-4 sm:grid-cols-2">
            <div><p className="text-xs font-semibold text-ink-soft">Work email</p><p className="mt-1 text-sm">{profile.email || '—'}</p></div>
            <div><p className="text-xs font-semibold text-ink-soft">Status</p><div className="mt-1"><Status value={profile.status} /></div></div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            {[
              ['phone', 'Phone'],
              ['address', 'Address'],
              ['emergency_contact_name', 'Emergency contact'],
              ['emergency_contact_phone', 'Emergency phone'],
              ['marital_status', 'Marital status'],
              ['blood_group', 'Blood group'],
              ['nationality', 'Nationality'],
            ].map(([name, label]) => (
              <label key={name} className="text-xs font-semibold text-ink-soft">
                {label}
                <input className="input mt-1.5" value={profileForm[name] ?? ''} onChange={(event) => setProfileForm((current) => ({ ...current, [name]: event.target.value }))} />
              </label>
            ))}
          </div>
          <div className="mt-5 flex justify-end">
            <button type="button" className="btn-primary" onClick={saveProfile} disabled={saving}>{saving && <Spinner className="h-4 w-4" />}Save profile</button>
          </div>
        </div>
      )}
      {tab === 'payslips' && (
        <SimpleTable
          rows={payslips}
          empty="No payslips have been issued yet."
          columns={[
            { key: 'payslip_number', label: 'Payslip', render: (row) => <Primary title={row.payslip_number} subtitle={dateLabel(row.created_at)} /> },
            { key: 'gross', label: 'Gross', render: (row) => <Money value={row.gross} /> },
            { key: 'net_payable', label: 'Net payable', render: (row) => <Money value={row.net_payable} /> },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
            {
              key: 'actions',
              label: '',
              render: (row) => (
                <div className="flex justify-end gap-2">
                  <button type="button" className="btn-secondary" onClick={() => showPayslip(row)}>View</button>
                  <button type="button" className="btn-secondary" onClick={() => downloadFile(`/hr/ess/payslips/${row.id}/export`, `payslip-${row.payslip_number}.csv`)}>Download</button>
                </div>
              ),
            },
          ]}
        />
      )}
      {tab === 'leave' && (
        <div className="space-y-4">
          <div className="flex justify-end"><button type="button" className="btn-primary" onClick={() => setLeaveOpen(true)}>Request leave</button></div>
          <SimpleTable
            rows={balances}
            empty="No leave balances initialized."
            columns={[
              { key: 'leave_type', label: 'Type', render: (row) => <TypeBadge value={row.leave_type} /> },
              { key: 'financial_year', label: 'Financial year' },
              { key: 'opening', label: 'Opening', render: (row) => <Qty value={row.opening} /> },
              { key: 'accrued', label: 'Accrued', render: (row) => <Qty value={row.accrued} /> },
              { key: 'used', label: 'Used', render: (row) => <Qty value={row.used} /> },
              { key: 'pending', label: 'Pending', render: (row) => <Qty value={row.pending} /> },
              { key: 'available', label: 'Available', render: (row) => <Qty value={row.available} /> },
            ]}
          />
          <SimpleTable
            rows={leaves}
            empty="No leave requests yet."
            columns={[
              { key: 'leave_type', label: 'Type', render: (row) => <TypeBadge value={row.leave_type} /> },
              { key: 'start_date', label: 'From', render: (row) => dateLabel(row.start_date) },
              { key: 'end_date', label: 'To', render: (row) => dateLabel(row.end_date) },
              { key: 'days', label: 'Days', render: (row) => <Qty value={row.days} /> },
              { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
              {
                key: 'actions',
                label: '',
                render: (row) => ['draft', 'pending', 'approved'].includes(row.status) ? <button type="button" className="btn-secondary" onClick={() => cancelLeave(row)}>Cancel</button> : null,
              },
            ]}
          />
        </div>
      )}
      {tab === 'attendance' && (
        <SimpleTable
          rows={attendance}
          empty="No attendance records yet."
          columns={[
            { key: 'work_date', label: 'Date', render: (row) => dateLabel(row.work_date) },
            { key: 'check_in', label: 'Check in' },
            { key: 'check_out', label: 'Check out' },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
            { key: 'notes', label: 'Notes' },
          ]}
        />
      )}
      {tab === 'tax' && (
        <div className="space-y-4">
          <div className="card flex flex-wrap items-end gap-3 p-4">
            <label className="text-xs font-semibold text-ink-soft">Financial year<input className="input mt-1.5" value={form16Year} onChange={(event) => setForm16Year(event.target.value)} /></label>
            <button type="button" className="btn-primary" onClick={loadForm16}>Load Form 16 summary</button>
          </div>
          {form16 && <div className="card p-5"><JsonView value={form16} /></div>}
        </div>
      )}
      <Modal
        open={leaveOpen}
        onClose={() => !saving && setLeaveOpen(false)}
        title="Request leave"
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setLeaveOpen(false)} disabled={saving}>Cancel</button>
            <button type="button" className="btn-primary" onClick={submitLeave} disabled={saving}>{saving && <Spinner className="h-4 w-4" />}Submit</button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-xs font-semibold text-ink-soft">Leave type<select className="input mt-1.5" value={leaveForm.leave_type} onChange={(event) => setLeaveForm((current) => ({ ...current, leave_type: event.target.value }))}>{LEAVE_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}</select></label>
          <label className="text-xs font-semibold text-ink-soft">Start date<input type="date" className="input mt-1.5" value={leaveForm.start_date} onChange={(event) => setLeaveForm((current) => ({ ...current, start_date: event.target.value }))} /></label>
          <label className="text-xs font-semibold text-ink-soft">End date<input type="date" className="input mt-1.5" value={leaveForm.end_date} onChange={(event) => setLeaveForm((current) => ({ ...current, end_date: event.target.value }))} /></label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">Reason<textarea className="input mt-1.5" value={leaveForm.reason} onChange={(event) => setLeaveForm((current) => ({ ...current, reason: event.target.value }))} /></label>
        </div>
      </Modal>
      <Modal open={Boolean(detail)} onClose={() => setDetail(null)} title="Payslip detail" size="md">
        {detail && <JsonView value={detail} />}
      </Modal>
    </>
  )
}

export function MssPage() {
  const can = useAuth((state) => state.can)
  const [team, setTeam] = useState([])
  const [approvals, setApprovals] = useState([])
  const [exceptions, setExceptions] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const [teamResponse, approvalResponse, exceptionResponse] = await Promise.all([
        api.get('/hr/mss/team'),
        api.get('/hr/mss/approvals', { params: { size: 100 } }),
        api.get('/hr/mss/attendance-exceptions', { params: { size: 100 } }),
      ])
      setTeam(teamResponse.data.items ?? [])
      setApprovals(approvalResponse.data.items ?? [])
      setExceptions(exceptionResponse.data.items ?? [])
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load your team workspace.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  const decide = async (row, action) => {
    const reason = action === 'reject' ? window.prompt('Reason for rejection:') : ''
    if (action === 'reject' && !reason) return
    try {
      await api.post(`/hr/mss/leave-requests/${row.id}/${action}`, reason ? { reason } : {})
      toast.success(action === 'approve' ? 'Leave approved' : 'Leave rejected', `${row.leave_type} · ${dateLabel(row.start_date)}`)
      await load()
    } catch (requestError) {
      toast.error(`Could not ${action} leave`, apiErrorMessage(requestError))
    }
  }

  if (!can('hr.mss.use')) {
    return <EmptyState icon={ShieldCheck} title="Manager self-service required" description="Ask an administrator for the hr.mss.use permission." />
  }
  if (loading) return <div className="card p-10 text-center"><Spinner className="mx-auto h-6 w-6" /></div>
  if (error) return <EmptyState icon={ShieldCheck} title="Manager workspace unavailable" description={error} />

  return (
    <>
      <PageHeader
        eyebrow="Manager self-service"
        title="Team approvals"
        description="Direct-report directory, pending leave approvals and attendance exceptions."
        actions={<button type="button" className="btn-secondary" onClick={load}><RefreshCw size={15} />Refresh</button>}
      />
      <div className="space-y-6">
        <section>
          <h2 className="mb-2 text-sm font-semibold">Pending leave approvals ({approvals.length})</h2>
          {approvals.length ? approvals.map((row) => (
            <div key={row.id} className="card mb-2 flex flex-wrap items-center justify-between gap-3 p-4">
              <div>
                <p className="text-sm font-semibold">{row.leave_type} · {dateLabel(row.start_date)} → {dateLabel(row.end_date)}</p>
                <p className="text-xs text-muted">{row.reason || 'No reason supplied'} · {row.days} days</p>
              </div>
              <div className="flex items-center gap-2">
                <Status value={row.status} />
                <button type="button" className="btn-primary" onClick={() => decide(row, 'approve')}>Approve</button>
                <button type="button" className="btn-danger" onClick={() => decide(row, 'reject')}>Reject</button>
              </div>
            </div>
          )) : <div className="card p-6 text-center text-sm text-muted">No pending approvals.</div>}
        </section>
        <section>
          <h2 className="mb-2 text-sm font-semibold">My team ({team.length})</h2>
          <SimpleTable
            rows={team}
            empty="No direct reports are linked to your employee profile."
            columns={[
              { key: 'employee_code', label: 'Employee', render: (row) => <Primary title={row.name} subtitle={row.employee_code} /> },
              { key: 'designation', label: 'Designation' },
              { key: 'work_location', label: 'Location' },
              { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
            ]}
          />
        </section>
        <section>
          <h2 className="mb-2 text-sm font-semibold">Team attendance exceptions ({exceptions.length})</h2>
          <SimpleTable
            rows={exceptions}
            empty="No attendance exceptions for your team."
            columns={[
              { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
              { key: 'work_date', label: 'Date', render: (row) => dateLabel(row.work_date) },
              { key: 'resolution_status', label: 'Status', render: (row) => <Status value={row.resolution_status} /> },
              { key: 'resolution_notes', label: 'Notes' },
            ]}
          />
        </section>
      </div>
    </>
  )
}

export function RecruitmentOperationsPage() {
  const can = useAuth((state) => state.can)
  const [tab, setTab] = useState('jobs')
  const tabs = [
    { id: 'jobs', label: 'Job postings' },
    { id: 'candidates', label: 'Candidates' },
    { id: 'applications', label: 'Applications' },
    { id: 'interviews', label: 'Interviews' },
    { id: 'offers', label: 'Offers' },
  ]
  return (
    <div>
      <PageHeader
        eyebrow="People"
        title="Recruitment operations"
        description="Public job postings, candidate CRM with consent, applications, interview scheduling and offer lifecycle."
      />
      <div className="mb-4 flex flex-wrap gap-2">
        {tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(item.id)}>{item.label}</button>)}
      </div>
      {tab === 'jobs' && (
        <ResourcePage
          eyebrow="Hiring"
          title="Job postings"
          description="Create and publish career-site openings linked to approved requisitions."
          endpoint="/hr/job-postings"
          permission="hr.recruitment"
          createLabel="New job posting"
          canEdit={false}
          canDelete={false}
          emptyIcon={BriefcaseBusiness}
          columns={[
            { key: 'title', label: 'Job', render: (row) => <Primary title={row.title} subtitle={row.location || 'Location flexible'} /> },
            { key: 'requisition_id', label: 'Requisition', render: (row) => <Ref lookup="hrRequisitions" id={row.requisition_id} /> },
            { key: 'slug', label: 'Career slug' },
            { key: 'is_public', label: 'Public', render: (row) => (row.is_public ? 'Yes' : 'No') },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          ]}
          fields={[
            { name: 'requisition_id', label: 'Requisition', type: 'reference', lookup: 'hrRequisitions', required: true },
            { name: 'title', label: 'Job title', required: true },
            { name: 'location', label: 'Location' },
            { name: 'job_type', label: 'Job type', type: 'select', options: ['full_time', 'part_time', 'contract', 'intern'], default: 'full_time' },
            { name: 'closes_at', label: 'Closes at', type: 'datetime' },
            { name: 'is_public', label: 'Publish on career site', type: 'checkbox', default: true },
            { name: 'description', label: 'Description', type: 'textarea', colSpan: 2 },
            { name: 'channels_json', label: 'Channels (JSON)', type: 'json', colSpan: 2 },
          ]}
          rowActions={[
            {
              label: 'Publish',
              icon: BadgeCheck,
              tone: 'positive',
              show: (row) => can('hr.recruitment.update') && row.status === 'draft',
              onClick: async (row, ctx) => {
                try {
                  await api.post(`/hr/job-postings/${row.id}/publish`, {})
                  toast.success('Job published', row.title)
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not publish job', apiErrorMessage(error))
                }
              },
            },
          ]}
        />
      )}
      {tab === 'candidates' && (
        <ResourcePage
          eyebrow="Hiring"
          title="Candidates"
          description="Candidate CRM with consent status, source, talent pool and skill-based fit scoring."
          endpoint="/hr/candidates"
          permission="hr.recruitment"
          createLabel="New candidate"
          canEdit={false}
          canDelete={false}
          emptyIcon={UserRound}
          columns={[
            { key: 'first_name', label: 'Candidate', render: (row) => <Primary title={`${row.first_name} ${row.last_name ?? ''}`.trim()} subtitle={row.email || row.phone || 'No contact'} /> },
            { key: 'source', label: 'Source' },
            { key: 'consent_status', label: 'Consent', render: (row) => <Status value={row.consent_status} /> },
            { key: 'talent_pool', label: 'Talent pool', render: (row) => (row.talent_pool ? 'Yes' : 'No') },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          ]}
          fields={[
            { name: 'first_name', label: 'First name', required: true },
            { name: 'last_name', label: 'Last name' },
            { name: 'email', label: 'Email', type: 'email' },
            { name: 'phone', label: 'Phone' },
            { name: 'source', label: 'Source', default: 'referral' },
            { name: 'consent_status', label: 'Consent status', type: 'select', options: ['not_captured', 'granted', 'withdrawn'], default: 'not_captured' },
            { name: 'whatsapp_opt_in', label: 'WhatsApp opt-in', type: 'checkbox' },
            { name: 'talent_pool', label: 'Talent pool', type: 'checkbox' },
            { name: 'skills_json', label: 'Skills (JSON)', type: 'json', colSpan: 2 },
          ]}
          rowActions={[
            {
              label: 'Update consent',
              icon: ShieldCheck,
              show: (row) => can('hr.recruitment.update'),
              onClick: async (row, ctx) => {
                const next = row.consent_status === 'granted' ? 'withdrawn' : 'granted'
                try {
                  await api.post(`/hr/candidates/${row.id}/consent`, {
                    consent_status: next,
                    consent_text: next === 'granted' ? 'Candidate consent captured by recruiter' : 'Candidate withdrew consent',
                  })
                  toast.success('Consent updated', `${row.first_name} is now ${next}.`)
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not update consent', apiErrorMessage(error))
                }
              },
            },
            {
              label: 'Talent pool',
              icon: ClipboardList,
              show: (row) => can('hr.recruitment.update') && !row.talent_pool,
              onClick: async (row, ctx) => {
                try {
                  await api.post(`/hr/candidates/${row.id}/talent-pool`, { talent_pool: true })
                  toast.success('Added to talent pool', `${row.first_name} will be considered for future roles.`)
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not update talent pool', apiErrorMessage(error))
                }
              },
            },
            {
              label: 'Fit score',
              icon: BadgeCheck,
              onClick: async (row) => {
                try {
                  const { data } = await api.get(`/hr/candidates/${row.id}/fit-score`)
                  toast.success('Candidate fit score', `Score ${data.score}% across ${data.skill_count ?? 0} skills.`)
                } catch (error) {
                  toast.error('Could not score candidate', apiErrorMessage(error))
                }
              },
            },
            {
              label: 'Duplicates',
              icon: RefreshCw,
              onClick: async (row) => {
                try {
                  const { data } = await api.get('/hr/recruitment/candidates/duplicates', { params: row.phone ? { phone: row.phone } : { email: row.email } })
                  toast.success('Duplicate check complete', `${data.total ?? 0} matching candidate(s) found.`)
                } catch (error) {
                  toast.error('Could not check duplicates', apiErrorMessage(error))
                }
              },
            },
          ]}
        />
      )}
      {tab === 'applications' && (
        <ResourcePage
          eyebrow="Hiring"
          title="Applications"
          description="Pipeline applications with stage progression, SLA due dates and consent-gated offers."
          endpoint="/hr/applications"
          permission="hr.recruitment"
          createLabel="New application"
          canEdit={false}
          canDelete={false}
          emptyIcon={ClipboardList}
          filters={[{ name: 'status', label: 'All statuses', options: ['sourced', 'applied', 'screening', 'interview', 'offer', 'accepted', 'rejected', 'declined', 'expired'] }]}
          columns={[
            { key: 'candidate_id', label: 'Candidate', render: (row) => <Ref lookup="candidates" id={row.candidate_id} /> },
            { key: 'requisition_id', label: 'Requisition', render: (row) => <Ref lookup="hrRequisitions" id={row.requisition_id} /> },
            { key: 'source', label: 'Source' },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
            { key: 'sla_due_at', label: 'SLA due', render: (row) => dateLabel(row.sla_due_at) },
          ]}
          fields={[
            { name: 'candidate_id', label: 'Candidate', type: 'reference', lookup: 'candidates', required: true },
            { name: 'requisition_id', label: 'Requisition', type: 'reference', lookup: 'hrRequisitions', required: true },
            { name: 'source', label: 'Source', default: 'careers' },
            { name: 'status', label: 'Status', type: 'select', options: ['sourced', 'applied', 'screening', 'interview'], default: 'applied' },
          ]}
          rowActions={[
            {
              label: 'Advance stage',
              icon: BadgeCheck,
              show: (row) => can('hr.recruitment.update') && !['accepted', 'rejected', 'declined', 'expired'].includes(row.status),
              onClick: async (row, ctx) => {
                const stageId = window.prompt('Pipeline stage UUID:')
                if (!stageId) return
                try {
                  await api.post(`/hr/applications/${row.id}/stage`, { stage_id: stageId })
                  toast.success('Application advanced', 'Stage updated.')
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not advance application', apiErrorMessage(error))
                }
              },
            },
            {
              label: 'Create offer',
              icon: FileText,
              show: (row) => can('hr.recruitment.update') && ['interview', 'offer'].includes(row.status),
              onClick: async (row, ctx) => {
                const gross = window.prompt('Offer gross monthly salary:')
                if (!gross) return
                const effectiveDate = window.prompt('Effective date (YYYY-MM-DD):', isoToday()) || undefined
                const expiry = new Date(Date.now() + 7 * 86400000).toISOString()
                try {
                  await api.post(`/hr/applications/${row.id}/offers`, {
                    salary_json: { gross_monthly: gross },
                    ...(effectiveDate ? { effective_date: effectiveDate } : {}),
                    expires_at: expiry,
                  })
                  toast.success('Offer drafted', 'Submit and approve the offer from the Offers tab.')
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not create offer', apiErrorMessage(error))
                }
              },
            },
            {
              label: 'Reject',
              icon: XCircle,
              tone: 'danger',
              show: (row) => can('hr.recruitment.update') && !['accepted', 'rejected', 'declined', 'expired'].includes(row.status),
              onClick: async (row, ctx) => {
                const reason = window.prompt('Rejection reason:')
                if (!reason) return
                try {
                  await api.post(`/hr/applications/${row.id}/reject`, { reason })
                  toast.success('Application rejected', reason)
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not reject application', apiErrorMessage(error))
                }
              },
            },
          ]}
        />
      )}
      {tab === 'interviews' && <InterviewsPanel />}
      {tab === 'offers' && <OffersPanel />}
    </div>
  )
}

function InterviewsPanel() {
  const can = useAuth((state) => state.can)
  return (
    <ResourcePage
      eyebrow="Hiring"
      title="Interviews"
      description="Schedule interviews with conflict checks, rescheduling and cancellation audit."
      endpoint="/hr/interviews"
      permission="hr.recruitment"
      createLabel="Schedule interview"
      canEdit={false}
      canDelete={false}
      emptyIcon={CalendarCheck}
      headerActions={
        can('hr.recruitment.read') && (
          <button
            type="button"
            className="btn-secondary"
            onClick={async () => {
              const interviewer = window.prompt('Interviewer ID:')
              if (!interviewer) return
              try {
                const { data } = await api.get('/hr/interviews/conflicts', {
                  params: {
                    scheduled_at: new Date(Date.now() + 3600000).toISOString(),
                    duration_minutes: 60,
                    interviewer_ids: interviewer,
                  },
                })
                toast.success('Conflict check complete', data.has_conflict ? `${data.conflicts.length} conflict(s) found.` : 'No conflicts found.')
              } catch (error) {
                toast.error('Could not check conflicts', apiErrorMessage(error))
              }
            }}
          >
            Check conflicts
          </button>
        )
      }
      columns={[
        { key: 'application_id', label: 'Application', render: (row) => <Ref lookup="applications" id={row.application_id} /> },
        { key: 'scheduled_at', label: 'Scheduled', render: (row) => dateLabel(row.scheduled_at) },
        { key: 'duration_minutes', label: 'Minutes', align: 'right' },
        { key: 'timezone', label: 'Timezone' },
        { key: 'mode', label: 'Mode' },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
      ]}
      fields={[
        { name: 'application_id', label: 'Application', type: 'reference', lookup: 'applications', required: true },
        { name: 'scheduled_at', label: 'Scheduled at', type: 'datetime', default: isoDateTimeLocal(), required: true },
        { name: 'duration_minutes', label: 'Duration (minutes)', type: 'number', default: 60 },
        { name: 'timezone', label: 'Timezone', default: 'Asia/Kolkata' },
        { name: 'mode', label: 'Mode', type: 'select', options: ['video', 'phone', 'onsite'] },
        { name: 'location_or_link', label: 'Location or link' },
        { name: 'interviewer_ids', label: 'Interviewers (JSON)', type: 'json', colSpan: 2 },
      ]}
      rowActions={[
        {
          label: 'Reschedule',
          icon: RefreshCw,
          show: (row) => can('hr.recruitment.update') && row.status === 'scheduled',
          onClick: async (row, ctx) => {
            const value = window.prompt('New scheduled time (ISO):', isoDateTimeLocal())
            if (!value) return
            try {
              await api.post(`/hr/interviews/${row.id}/reschedule`, { scheduled_at: new Date(value).toISOString(), reason: 'Panel availability' })
              toast.success('Interview rescheduled', dateLabel(value))
              ctx.reload()
            } catch (error) {
              toast.error('Could not reschedule interview', apiErrorMessage(error))
            }
          },
        },
        {
          label: 'Cancel',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.recruitment.update') && row.status === 'scheduled',
          onClick: async (row, ctx) => {
            const reason = window.prompt('Cancellation reason:')
            if (!reason) return
            try {
              await api.post(`/hr/interviews/${row.id}/cancel`, { reason })
              toast.success('Interview cancelled', reason)
              ctx.reload()
            } catch (error) {
              toast.error('Could not cancel interview', apiErrorMessage(error))
            }
          },
        },
      ]}
    />
  )
}

function OffersPanel() {
  const can = useAuth((state) => state.can)
  const act = async (row, path, title, ctx, body = {}) => {
    try {
      await api.post(path, body)
      toast.success(title, row.number || String(row.id).slice(0, 8))
      ctx.reload()
    } catch (error) {
      toast.error(`Could not ${title.toLowerCase()}`, apiErrorMessage(error))
    }
  }
  return (
    <ResourcePage
      eyebrow="Hiring"
      title="Offers"
      description="Offer approval, e-signature reference, expiry, decline and acceptance-to-employee conversion."
      endpoint="/hr/offers"
      permission="hr.recruitment"
      fields={[]}
      canCreate={false}
      canEdit={false}
      canDelete={false}
      emptyIcon={FileText}
      headerActions={
        can('hr.recruitment.read') && (
          <button
            type="button"
            className="btn-secondary"
            onClick={async () => {
              try {
                const { data } = await api.get('/hr/offers/expiring', { params: { days: 7 } })
                toast.success('Expiring offers', `${data.total ?? 0} sent offer(s) expire within 7 days.`)
              } catch (error) {
                toast.error('Could not load expiring offers', apiErrorMessage(error))
              }
            }}
          >
            Expiring soon
          </button>
        )
      }
      columns={[
        { key: 'number', label: 'Offer', render: (row) => <Primary title={row.number || String(row.id).slice(0, 8)} subtitle={row.esignature_reference || 'No e-sign reference'} /> },
        { key: 'application_id', label: 'Application', render: (row) => <Ref lookup="applications" id={row.application_id} /> },
        { key: 'effective_date', label: 'Effective', render: (row) => dateLabel(row.effective_date) },
        { key: 'expires_at', label: 'Expires', render: (row) => dateLabel(row.expires_at) },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
      ]}
      rowActions={[
        {
          label: 'Submit',
          icon: ClipboardList,
          show: (row) => can('hr.recruitment.update') && row.status === 'draft',
          onClick: (row, ctx) => act(row, `/hr/offers/${row.id}/submit`, 'Offer submitted', ctx),
        },
        {
          label: 'Approve',
          icon: BadgeCheck,
          tone: 'positive',
          show: (row) => can('hr.recruitment.approve') && row.status === 'pending_approval',
          onClick: (row, ctx) => act(row, `/hr/offers/${row.id}/decision?approve=true`, 'Offer approved', ctx, {}),
        },
        {
          label: 'Reject',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.recruitment.approve') && row.status === 'pending_approval',
          onClick: (row, ctx) => act(row, `/hr/offers/${row.id}/decision?approve=false`, 'Offer rejected', ctx, { reason: 'Offer rejected' }),
        },
        {
          label: 'Send',
          icon: FileText,
          show: (row) => can('hr.recruitment.update') && row.status === 'approved',
          onClick: (row, ctx) => act(row, `/hr/offers/${row.id}/send`, 'Offer sent', ctx),
        },
        {
          label: 'Accept',
          icon: BadgeCheck,
          tone: 'positive',
          show: (row) => can('hr.recruitment.approve') && row.status === 'sent',
          onClick: async (row, ctx) => {
            const code = window.prompt('Employee code for onboarding:')
            if (!code) return
            try {
              await api.post(`/hr/offers/${row.id}/accept`, { employee_code: code, date_of_joining: isoToday() })
              toast.success('Offer accepted', `Employee ${code} created.`)
              ctx.reload()
            } catch (error) {
              toast.error('Could not accept offer', apiErrorMessage(error))
            }
          },
        },
        {
          label: 'Decline',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.recruitment.update') && row.status === 'sent',
          onClick: (row, ctx) => {
            const reason = window.prompt('Decline reason:')
            if (!reason) return
            return act(row, `/hr/offers/${row.id}/decline`, 'Offer declined', ctx, { reason })
          },
        },
        {
          label: 'Expire',
          icon: RefreshCw,
          show: (row) => can('hr.recruitment.update') && row.status === 'sent',
          onClick: (row, ctx) => act(row, `/hr/offers/${row.id}/expire`, 'Offer expired', ctx),
        },
      ]}
    />
  )
}

export function CareersPage() {
  const [jobs, setJobs] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const [form, setForm] = useState({ first_name: '', last_name: '', email: '', phone: '', consent_text: '' })
  const [saving, setSaving] = useState(false)
  const [applied, setApplied] = useState(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await api.get('/hr/careers')
      setJobs(response.data.items ?? [])
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load open roles.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  const apply = async () => {
    setSaving(true)
    try {
      const response = await api.post(`/hr/careers/${selected.slug}/apply`, {
        ...form,
        consent_status: 'granted',
      })
      setApplied(response.data)
      setForm({ first_name: '', last_name: '', email: '', phone: '', consent_text: '' })
      toast.success('Application received', 'Our recruiting team will contact you.')
    } catch (requestError) {
      toast.error('Could not submit application', apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl px-6 py-10">
      <PageHeader
        eyebrow="Careers"
        title="Open roles"
        description="Explore current openings and apply with consent to processing your recruitment data."
      />
      {error && <div className="alert-error mb-4">{error}</div>}
      {loading ? <div className="card p-10 text-center"><Spinner className="mx-auto h-6 w-6" /></div> : (
        <div className="grid gap-4 md:grid-cols-2">
          {jobs.map((job) => (
            <div key={job.slug} className="card p-5">
              <h2 className="text-lg font-semibold">{job.title}</h2>
              <p className="mt-1 text-sm text-muted">{job.location || 'Remote'} · {job.job_type || 'Full time'}</p>
              <p className="mt-3 whitespace-pre-wrap text-sm text-ink-soft">{job.description || 'No description provided.'}</p>
              <button type="button" className="btn-primary mt-4" onClick={() => { setSelected(job); setApplied(null) }}>Apply</button>
            </div>
          ))}
          {!jobs.length && <EmptyState icon={BriefcaseBusiness} title="No open roles" description="Check back soon for new openings." />}
        </div>
      )}
      <Modal
        open={Boolean(selected)}
        onClose={() => !saving && setSelected(null)}
        title={selected ? `Apply · ${selected.title}` : 'Apply'}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setSelected(null)} disabled={saving}>Close</button>
            <button type="button" className="btn-primary" onClick={apply} disabled={saving || !form.email}>{saving && <Spinner className="h-4 w-4" />}Submit application</button>
          </>
        }
      >
        {applied ? (
          <div className="space-y-2 text-sm">
            <p className="font-semibold">Application submitted</p>
            <p className="text-muted">Application ID: {applied.application_id}</p>
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">First name<input className="input mt-1.5" value={form.first_name} onChange={(event) => setForm((current) => ({ ...current, first_name: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Last name<input className="input mt-1.5" value={form.last_name} onChange={(event) => setForm((current) => ({ ...current, last_name: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Email<input type="email" className="input mt-1.5" value={form.email} onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Phone<input className="input mt-1.5" value={form.phone} onChange={(event) => setForm((current) => ({ ...current, phone: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">Consent notice<textarea className="input mt-1.5" value={form.consent_text} onChange={(event) => setForm((current) => ({ ...current, consent_text: event.target.value }))} placeholder="Consent to process my application data for recruitment." /></label>
          </div>
        )}
      </Modal>
    </div>
  )
}
