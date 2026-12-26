import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  BadgeCheck,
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

const EMPLOYMENT_TYPES = ['full_time', 'part_time', 'contract', 'intern']
const LEAVE_TYPES = ['casual', 'sick', 'earned', 'unpaid', 'maternity', 'paternity']
const MOVEMENT_TYPES = ['transfer', 'promotion', 'confirmation', 'salary_revision', 'rehire']

const isoToday = () => new Date().toISOString().slice(0, 10)
const isoMonthStart = () => `${isoToday().slice(0, 8)}01`
const isoDatePlusDays = (days) => {
  const date = new Date(`${isoToday()}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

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
    <pre className="max-h-[440px] overflow-auto rounded-xl bg-surface-2 p-4 text-xs text-ink-soft">
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}

export function EmployeeProfilePage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const can = useAuth((state) => state.can)
  const [employee, setEmployee] = useState(null)
  const [movements, setMovements] = useState([])
  const [documents, setDocuments] = useState([])
  const [settlements, setSettlements] = useState([])
  const [history, setHistory] = useState([])
  const [tab, setTab] = useState('overview')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [modal, setModal] = useState(null)
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState({})
  const [provisionOpen, setProvisionOpen] = useState(false)
  const [provisionEmail, setProvisionEmail] = useState('')
  const [provisionRole, setProvisionRole] = useState('')
  const [provisionRoles, setProvisionRoles] = useState([])
  const [provisionMenus, setProvisionMenus] = useState([])
  const [provisionMenuKeys, setProvisionMenuKeys] = useState([])
  const [provisionResult, setProvisionResult] = useState(null)
  const [provisionSaving, setProvisionSaving] = useState(false)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const [employeeResponse, movementResponse, documentResponse, settlementResponse, historyResponse] =
        await Promise.all([
          api.get(`/hr/employees/${id}`),
          api.get(`/hr/employees/${id}/movements`, { params: { size: 100 } }),
          api.get(`/hr/employees/${id}/documents`, { params: { size: 100 } }),
          api.get(`/hr/employees/${id}/exit-settlements`, { params: { size: 100 } }),
          api.get(`/hr/employees/${id}/history`, { params: { size: 100 } }),
        ])
      setEmployee(employeeResponse.data)
      setMovements(movementResponse.data.items ?? [])
      setDocuments(documentResponse.data.items ?? [])
      setSettlements(settlementResponse.data.items ?? [])
      setHistory(historyResponse.data.items ?? [])
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load employee profile.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [id])

  const openModal = (type, initial = {}) => {
    setForm(initial)
    setModal(type)
  }

  const submitModal = async () => {
    setSaving(true)
    try {
      if (modal === 'movement') {
        await api.post(`/hr/employees/${id}/movements`, {
          movement_type: form.movement_type,
          effective_date: form.effective_date,
          ...(form.to_designation ? { to_designation: form.to_designation } : {}),
          ...(form.to_grade ? { to_grade: form.to_grade } : {}),
          ...(form.new_salary ? { new_salary: form.new_salary } : {}),
          ...(form.reason ? { reason: form.reason } : {}),
          apply_immediately: form.apply_immediately !== false,
        })
        toast.success('Movement recorded', 'Employee job or compensation history was updated.')
      } else if (modal === 'document') {
        await api.post(`/hr/employees/${id}/documents`, {
          document_type: form.document_type,
          document_id: form.document_id,
          ...(form.valid_from ? { valid_from: form.valid_from } : {}),
          ...(form.valid_to ? { valid_to: form.valid_to } : {}),
        })
        toast.success('Document attached', 'The employee document is pending verification.')
      } else if (modal === 'settlement') {
        await api.post(`/hr/employees/${id}/exit-settlements`, {
          date_of_exit: form.date_of_exit,
          other_recoveries: form.other_recoveries || '0',
          other_payments: form.other_payments || '0',
          ...(form.notice_period_days ? { notice_period_days: Number(form.notice_period_days) } : {}),
          ...(form.leave_encashment_days ? { leave_encashment_days: form.leave_encashment_days } : {}),
          ...(form.notes ? { notes: form.notes } : {}),
        })
        toast.success('Exit settlement created', 'The full-and-final settlement is ready for approval.')
      }
      setModal(null)
      await load()
    } catch (requestError) {
      toast.error('Could not save employee record', apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const verifyDocument = async (row) => {
    try {
      await api.post(`/hr/employee-documents/${row.id}/verify`, { status: 'verified' })
      toast.success('Document verified', row.document_type)
      await load()
    } catch (requestError) {
      toast.error('Could not verify document', apiErrorMessage(requestError))
    }
  }

  const approveSettlement = async (row) => {
    try {
      await api.post(`/hr/exit-settlements/${row.id}/approve`, {})
      toast.success('Settlement approved', row.number || String(row.id).slice(0, 8))
      await load()
    } catch (requestError) {
      toast.error('Could not approve settlement', apiErrorMessage(requestError))
    }
  }

  const paySettlement = async (row) => {
    const reference = window.prompt('Payment reference:')
    if (!reference) return
    try {
      await api.post(`/hr/exit-settlements/${row.id}/pay`, { payment_reference: reference })
      toast.success('Settlement paid', reference)
      await load()
    } catch (requestError) {
      toast.error('Could not pay settlement', apiErrorMessage(requestError))
    }
  }

  const openProvision = async () => {
    setProvisionOpen(true)
    setProvisionResult(null)
    setProvisionEmail(employee?.email ?? '')
    setProvisionMenuKeys([])
    try {
      const [roleResponse, menuResponse] = await Promise.all([
        api.get('/hr/provisionable-roles'),
        api.get('/roles/menu/catalog'),
      ])
      setProvisionRoles(roleResponse.data)
      setProvisionMenus(menuResponse.data)
      const preferred = roleResponse.data.find((role) => role.slug === 'team_member') ?? roleResponse.data[0]
      setProvisionRole(preferred?.id ?? '')
    } catch (requestError) {
      setProvisionRoles([])
      setProvisionRole('')
      setProvisionMenus([])
      toast.error('Could not load roles and menus', apiErrorMessage(requestError))
    }
  }

  const closeProvision = () => {
    if (provisionSaving) return
    setProvisionOpen(false)
    setProvisionResult(null)
  }

  const submitProvision = async () => {
    setProvisionSaving(true)
    try {
      const { data } = await api.post(`/hr/employees/${id}/provision-user`, {
        email: provisionEmail.trim(),
        ...(provisionRole ? { role_id: provisionRole } : {}),
        menu_keys: provisionMenuKeys,
      })
      setProvisionResult(data)
      setEmployee((current) => (current ? { ...current, user_id: data.user_id } : current))
      toast.success('User provisioned', `${data.email} can now sign in with the temporary password.`)
    } catch (requestError) {
      toast.error('Could not provision user', apiErrorMessage(requestError))
    } finally {
      setProvisionSaving(false)
    }
  }

  const copyCredentials = async () => {
    if (!provisionResult) return
    const text = `Email: ${provisionResult.email}\nTemporary password: ${provisionResult.temporary_password}`
    try {
      await navigator.clipboard.writeText(text)
      toast.success('Credentials copied', 'Share them securely and ask the employee to change the password.')
    } catch {
      toast.error('Could not copy', 'Select and copy the temporary password manually.')
    }
  }

  const rehire = async () => {
    const effectiveDate = window.prompt('Rehire effective date (YYYY-MM-DD):', isoToday())
    if (!effectiveDate) return
    try {
      await api.post(`/hr/employees/${id}/rehire`, {
        effective_date: effectiveDate,
        reason: 'Rehire',
      })
      toast.success('Employee rehired', effectiveDate)
      await load()
    } catch (requestError) {
      toast.error('Could not rehire employee', apiErrorMessage(requestError))
    }
  }

  if (loading) {
    return (
      <div className="card p-10 text-center">
        <Spinner className="mx-auto h-6 w-6" />
      </div>
    )
  }

  if (error || !employee) {
    return (
      <EmptyState
        icon={UserRound}
        title="Employee profile unavailable"
        description={error || 'The employee could not be found.'}
        action={
          <button type="button" className="btn-secondary" onClick={() => navigate('/hr/employees')}>
            Back to employees
          </button>
        }
      />
    )
  }

  const fullName = `${employee.first_name} ${employee.last_name ?? ''}`.trim()
  const tabs = [
    { id: 'overview', label: 'Overview' },
    { id: 'movements', label: `Movements (${movements.length})` },
    { id: 'documents', label: `Documents (${documents.length})` },
    { id: 'settlements', label: `F&F (${settlements.length})` },
    { id: 'history', label: 'History' },
  ]

  return (
    <>
      <PageHeader
        eyebrow="People"
        title={fullName}
        description={`${employee.employee_code} · ${employee.designation || 'No designation'} · ${employee.work_location || 'Location not set'}`}
        actions={
          <>
            <Link to="/hr/employees" className="btn-secondary">Back to employees</Link>
            {can('hr.employee.update') && employee.status === 'exited' && (
              <button type="button" className="btn-primary" onClick={rehire}>Rehire</button>
            )}
            {can('hr.employee.update') && employee.user_id == null && (
              <button type="button" className="btn-primary" onClick={openProvision}>
                Provision login
              </button>
            )}
            {can('hr.employee.update') && (
              <button
                type="button"
                className="btn-primary"
                onClick={() => openModal('movement', { movement_type: 'promotion', effective_date: isoToday(), apply_immediately: true })}
              >
                Record movement
              </button>
            )}
          </>
        }
      />
      <div className="card mb-6 grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-4">
        <div><p className="text-xs font-semibold text-ink-soft">Status</p><div className="mt-1"><Status value={employee.status} /></div></div>
        <div><p className="text-xs font-semibold text-ink-soft">Department</p><p className="mt-1 text-sm"><Ref lookup="departments" id={employee.department_id} /></p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Reporting manager</p><p className="mt-1 text-sm"><Ref lookup="employees" id={employee.reporting_manager_id} /></p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Grade / Position</p><p className="mt-1 text-sm">{employee.grade || '—'} · {employee.position_code || '—'}</p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Legal entity</p><p className="mt-1 text-sm">{employee.legal_entity || '—'}</p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Cost centre</p><p className="mt-1 text-sm">{employee.cost_center_code || '—'}</p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Date of joining</p><p className="mt-1 text-sm">{dateLabel(employee.date_of_joining)}</p></div>
        <div><p className="text-xs font-semibold text-ink-soft">Salary</p><p className="mt-1 text-sm"><Money value={employee.salary} /></p></div>
      </div>
      <div className="mb-4 flex flex-wrap gap-2">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            className={tab === item.id ? 'btn-primary' : 'btn-secondary'}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {tab === 'overview' && (
        <div className="card grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
          <div><p className="text-xs font-semibold text-ink-soft">Work email</p><p className="mt-1 text-sm">{employee.email || '—'}</p></div>
          <div><p className="text-xs font-semibold text-ink-soft">Phone</p><p className="mt-1 text-sm">{employee.phone || '—'}</p></div>
          <div><p className="text-xs font-semibold text-ink-soft">Emergency contact</p><p className="mt-1 text-sm">{employee.emergency_contact_name || '—'} {employee.emergency_contact_phone || ''}</p></div>
          <div><p className="text-xs font-semibold text-ink-soft">Probation end</p><p className="mt-1 text-sm">{dateLabel(employee.probation_end_date)}</p></div>
          <div><p className="text-xs font-semibold text-ink-soft">Confirmation date</p><p className="mt-1 text-sm">{dateLabel(employee.confirmation_date)}</p></div>
          <div><p className="text-xs font-semibold text-ink-soft">Exit date</p><p className="mt-1 text-sm">{dateLabel(employee.date_of_exit)}</p></div>
          <div className="sm:col-span-2 lg:col-span-3"><p className="text-xs font-semibold text-ink-soft">Address</p><p className="mt-1 whitespace-pre-wrap text-sm">{employee.address || '—'}</p></div>
        </div>
      )}
      {tab === 'movements' && (
        <div className="card overflow-x-auto">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <p className="text-sm font-semibold">Job and compensation movements</p>
            {can('hr.employee.update') && (
              <button type="button" className="btn-primary" onClick={() => openModal('movement', { movement_type: 'transfer', effective_date: isoToday(), apply_immediately: true })}>
                New movement
              </button>
            )}
          </div>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft">
                <th className="px-4 py-3">Type</th><th className="px-4 py-3">Effective</th><th className="px-4 py-3">Designation</th><th className="px-4 py-3">Grade</th><th className="px-4 py-3">Salary</th><th className="px-4 py-3">Status</th>
              </tr>
            </thead>
            <tbody>
              {movements.map((row) => (
                <tr key={row.id} className="border-b border-line/60 last:border-0">
                  <td className="px-4 py-3"><TypeBadge value={row.movement_type} /></td>
                  <td className="px-4 py-3">{dateLabel(row.effective_date)}</td>
                  <td className="px-4 py-3">{row.to_designation || '—'}</td>
                  <td className="px-4 py-3">{row.to_grade || '—'}</td>
                  <td className="px-4 py-3"><Money value={row.new_salary} /></td>
                  <td className="px-4 py-3"><Status value={row.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!movements.length && <div className="p-6 text-center text-sm text-muted">No movements recorded.</div>}
        </div>
      )}
      {tab === 'documents' && (
        <div className="card overflow-x-auto">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <p className="text-sm font-semibold">Employee documents</p>
            {can('hr.employee.update') && (
              <button type="button" className="btn-primary" onClick={() => openModal('document', { document_type: 'pan' })}>Attach document</button>
            )}
          </div>
          <table className="w-full text-sm">
            <thead><tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft"><th className="px-4 py-3">Type</th><th className="px-4 py-3">Document ID</th><th className="px-4 py-3">Valid to</th><th className="px-4 py-3">Status</th><th className="px-4 py-3" /></tr></thead>
            <tbody>
              {documents.map((row) => (
                <tr key={row.id} className="border-b border-line/60 last:border-0">
                  <td className="px-4 py-3"><TypeBadge value={row.document_type} /></td>
                  <td className="px-4 py-3 font-mono text-xs">{row.document_id}</td>
                  <td className="px-4 py-3">{dateLabel(row.valid_to)}</td>
                  <td className="px-4 py-3"><Status value={row.status} /></td>
                  <td className="px-4 py-3 text-right">
                    {can('hr.employee.update') && row.status !== 'verified' && (
                      <button type="button" className="btn-secondary" onClick={() => verifyDocument(row)}>Verify</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!documents.length && <div className="p-6 text-center text-sm text-muted">No documents attached.</div>}
        </div>
      )}
      {tab === 'settlements' && (
        <div className="card overflow-x-auto">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <p className="text-sm font-semibold">Full-and-final settlements</p>
            {can('hr.employee.update') && (
              <button type="button" className="btn-primary" onClick={() => openModal('settlement', { date_of_exit: isoToday() })}>New settlement</button>
            )}
          </div>
          <table className="w-full text-sm">
            <thead><tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft"><th className="px-4 py-3">Date of exit</th><th className="px-4 py-3">Gratuity</th><th className="px-4 py-3">Leave encashment</th><th className="px-4 py-3">Net payable</th><th className="px-4 py-3">Status</th><th className="px-4 py-3" /></tr></thead>
            <tbody>
              {settlements.map((row) => (
                <tr key={row.id} className="border-b border-line/60 last:border-0">
                  <td className="px-4 py-3">{dateLabel(row.date_of_exit)}</td>
                  <td className="px-4 py-3"><Money value={row.gratuity_amount} /></td>
                  <td className="px-4 py-3"><Money value={row.leave_encashment_amount} /></td>
                  <td className="px-4 py-3"><Money value={row.net_payable} /></td>
                  <td className="px-4 py-3"><Status value={row.status} /></td>
                  <td className="px-4 py-3 text-right">
                    {can('hr.employee.update') && row.status === 'draft' && <button type="button" className="btn-secondary" onClick={() => approveSettlement(row)}>Approve</button>}
                    {can('hr.employee.update') && row.status === 'approved' && <button type="button" className="btn-primary" onClick={() => paySettlement(row)}>Pay</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!settlements.length && <div className="p-6 text-center text-sm text-muted">No settlements yet.</div>}
        </div>
      )}
      {tab === 'history' && (
        <div className="card p-5">
          {history.length ? <JsonView value={history} /> : <p className="text-sm text-muted">No history records found.</p>}
        </div>
      )}
      <Modal
        open={Boolean(modal)}
        onClose={() => !saving && setModal(null)}
        title={modal === 'movement' ? 'Record employee movement' : modal === 'document' ? 'Attach employee document' : 'Create exit settlement'}
        size="md"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setModal(null)} disabled={saving}>Cancel</button>
            <button type="button" className="btn-primary" onClick={submitModal} disabled={saving}>{saving && <Spinner className="h-4 w-4" />}Save</button>
          </>
        }
      >
        {modal === 'movement' && (
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">Movement type<select className="input mt-1.5" value={form.movement_type ?? ''} onChange={(event) => setForm((current) => ({ ...current, movement_type: event.target.value }))}>{MOVEMENT_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}</select></label>
            <label className="text-xs font-semibold text-ink-soft">Effective date<input type="date" className="input mt-1.5" value={form.effective_date ?? ''} onChange={(event) => setForm((current) => ({ ...current, effective_date: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Designation<input className="input mt-1.5" value={form.to_designation ?? ''} onChange={(event) => setForm((current) => ({ ...current, to_designation: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Grade<input className="input mt-1.5" value={form.to_grade ?? ''} onChange={(event) => setForm((current) => ({ ...current, to_grade: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">New salary<input type="number" className="input mt-1.5" value={form.new_salary ?? ''} onChange={(event) => setForm((current) => ({ ...current, new_salary: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Reason<input className="input mt-1.5" value={form.reason ?? ''} onChange={(event) => setForm((current) => ({ ...current, reason: event.target.value }))} /></label>
            <label className="flex items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={form.apply_immediately !== false} onChange={(event) => setForm((current) => ({ ...current, apply_immediately: event.target.checked }))} />Apply immediately</label>
          </div>
        )}
        {modal === 'document' && (
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">Document type<input className="input mt-1.5" value={form.document_type ?? ''} onChange={(event) => setForm((current) => ({ ...current, document_type: event.target.value }))} placeholder="pan, aadhaar, passport…" /></label>
            <label className="text-xs font-semibold text-ink-soft">Stored document ID<input className="input mt-1.5" value={form.document_id ?? ''} onChange={(event) => setForm((current) => ({ ...current, document_id: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Valid from<input type="date" className="input mt-1.5" value={form.valid_from ?? ''} onChange={(event) => setForm((current) => ({ ...current, valid_from: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Valid to<input type="date" className="input mt-1.5" value={form.valid_to ?? ''} onChange={(event) => setForm((current) => ({ ...current, valid_to: event.target.value }))} /></label>
          </div>
        )}
        {modal === 'settlement' && (
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">Date of exit<input type="date" className="input mt-1.5" value={form.date_of_exit ?? ''} onChange={(event) => setForm((current) => ({ ...current, date_of_exit: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Notice period days<input type="number" className="input mt-1.5" value={form.notice_period_days ?? ''} onChange={(event) => setForm((current) => ({ ...current, notice_period_days: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Leave encashment days<input type="number" className="input mt-1.5" value={form.leave_encashment_days ?? ''} onChange={(event) => setForm((current) => ({ ...current, leave_encashment_days: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Other recoveries<input type="number" className="input mt-1.5" value={form.other_recoveries ?? ''} onChange={(event) => setForm((current) => ({ ...current, other_recoveries: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft">Other payments<input type="number" className="input mt-1.5" value={form.other_payments ?? ''} onChange={(event) => setForm((current) => ({ ...current, other_payments: event.target.value }))} /></label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">Notes<textarea className="input mt-1.5" value={form.notes ?? ''} onChange={(event) => setForm((current) => ({ ...current, notes: event.target.value }))} /></label>
          </div>
        )}
      </Modal>
      <Modal
        open={provisionOpen}
        onClose={closeProvision}
        title={provisionResult ? 'Employee login created' : 'Provision employee login'}
        description={provisionResult ? 'Share these credentials securely with the employee.' : 'Create an employee login and assign its starting role.'}
        size="sm"
        footer={
          provisionResult ? (
            <button type="button" className="btn-primary" onClick={closeProvision}>Done</button>
          ) : (
            <>
              <button type="button" className="btn-secondary" onClick={closeProvision} disabled={provisionSaving}>Cancel</button>
              <button type="button" className="btn-primary" onClick={submitProvision} disabled={provisionSaving || !provisionEmail.trim()}>
                {provisionSaving && <Spinner className="h-4 w-4" />}Provision login
              </button>
            </>
          )
        }
      >
        {provisionResult ? (
          <div className="space-y-4">
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs leading-relaxed text-emerald-900">
              The login is active and linked to this employee. Share the temporary password once, then ask the employee to change it from Security settings.
            </div>
            <dl className="grid gap-3 text-sm">
              <div><dt className="text-xs font-semibold text-ink-soft">Work email</dt><dd className="mt-1 rounded-xl bg-surface-2 px-3 py-2 font-mono text-xs text-ink">{provisionResult.email}</dd></div>
              <div><dt className="text-xs font-semibold text-ink-soft">Role</dt><dd className="mt-1 text-ink">{provisionResult.role_name}</dd></div>
              <div><dt className="text-xs font-semibold text-ink-soft">Temporary password</dt><dd className="mt-1 rounded-xl bg-surface-2 px-3 py-2 font-mono text-xs text-ink break-all">{provisionResult.temporary_password}</dd></div>
            </dl>
            <button type="button" className="btn-secondary" onClick={copyCredentials}>Copy credentials</button>
          </div>
        ) : (
          <div className="grid gap-4">
            <label className="text-xs font-semibold text-ink-soft">
              Work email
              <input type="email" className="input mt-1.5" value={provisionEmail} onChange={(event) => setProvisionEmail(event.target.value)} placeholder="employee@company.com" />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Starting role
              <select className="input mt-1.5" value={provisionRole} onChange={(event) => setProvisionRole(event.target.value)}>
                {!provisionRoles.length && <option value="">Team Member</option>}
                {provisionRoles.map((role) => (
                  <option key={role.id} value={role.id}>{role.name}{role.slug === 'team_member' ? ' (default)' : ''}</option>
                ))}
              </select>
            </label>
            <div>
              <div className="text-xs font-semibold text-ink-soft">Menu access</div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => setProvisionMenuKeys([])}
                  className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${provisionMenuKeys.length ? 'border-line text-muted hover:text-ink' : 'border-primary bg-primary-soft text-primary'}`}
                >
                  Inherit from role
                </button>
                {provisionMenus.map((menu) => {
                  const selected = provisionMenuKeys.includes(menu.key)
                  return (
                    <button
                      key={menu.key}
                      type="button"
                      onClick={() => setProvisionMenuKeys((current) => selected ? current.filter((key) => key !== menu.key) : [...current, menu.key])}
                      className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${selected ? 'border-primary bg-primary-soft text-primary' : 'border-line text-muted hover:text-ink'}`}
                    >
                      {menu.label}
                    </button>
                  )
                })}
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed text-muted">
                Leave unselected to inherit menus from the role. Menus control navigation only; actions still require permissions from the role.
              </p>
            </div>
            <p className="text-xs leading-relaxed text-muted">
              Team Member gives HR self-service and project access. Choose Manager to also enable team approvals. To grant CRM screens, assign a CRM role or a custom role with CRM permissions.
            </p>
          </div>
        )}
      </Modal>
    </>
  )
}

function AttendanceExceptionsPanel() {
  const can = useAuth((state) => state.can)
  const [open, setOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [form, setForm] = useState({ exception_id: '', status: 'present', reason: '' })
  const [saving, setSaving] = useState(false)

  const regularize = async () => {
    if (!form.reason.trim()) {
      toast.error('Reason required', 'Enter a reason for attendance regularization.')
      return
    }
    setSaving(true)
    try {
      await api.post('/hr/attendance/regularize', {
        exception_id: form.exception_id,
        status: form.status,
        reason: form.reason.trim(),
      })
      toast.success('Attendance regularized', 'The exception was resolved and audited.')
      setOpen(false)
      setRefreshKey((key) => key + 1)
    } catch (error) {
      toast.error('Could not regularize attendance', apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="People"
        title="Attendance exceptions"
        description="Missing punches, anomalies and regularization requests."
        endpoint="/hr/attendance/exceptions"
        permission="hr.attendance"
        fields={[]}
        canCreate={false}
        canEdit={false}
        canDelete={false}
        columns={[
          { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
          { key: 'exception_type', label: 'Exception', render: (row) => <TypeBadge value={row.exception_type} /> },
          { key: 'work_date', label: 'Date', render: (row) => dateLabel(row.work_date) },
          { key: 'resolution_status', label: 'Status', render: (row) => <Status value={row.resolution_status} /> },
          { key: 'resolution_notes', label: 'Notes' },
        ]}
        rowActions={[
          {
            label: 'Regularize',
            icon: BadgeCheck,
            show: (row) => can('hr.attendance.update') && row.resolution_status !== 'resolved',
            onClick: (row) => {
              setForm({ exception_id: row.id, status: 'present', reason: '' })
              setOpen(true)
            },
          },
        ]}
      />
      <Modal
        open={open}
        onClose={() => !saving && setOpen(false)}
        title="Regularize attendance exception"
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setOpen(false)} disabled={saving}>Cancel</button>
            <button type="button" className="btn-primary" onClick={regularize} disabled={saving}>{saving && <Spinner className="h-4 w-4" />}Regularize</button>
          </>
        }
      >
        <div className="space-y-4">
          <label className="block text-xs font-semibold text-ink-soft">Outcome<select className="input mt-1.5" value={form.status} onChange={(event) => setForm((current) => ({ ...current, status: event.target.value }))}>{['present', 'half_day', 'leave', 'holiday', 'absent', 'resolved'].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
          <label className="block text-xs font-semibold text-ink-soft">Reason<textarea className="input mt-1.5" value={form.reason} onChange={(event) => setForm((current) => ({ ...current, reason: event.target.value }))} /></label>
        </div>
      </Modal>
    </>
  )
}

export function AttendanceAdminPage() {
  const [tab, setTab] = useState('shifts')
  const tabs = [
    { id: 'shifts', label: 'Shifts' },
    { id: 'holidays', label: 'Holidays' },
    { id: 'rosters', label: 'Rosters' },
    { id: 'comp-off', label: 'Comp-off' },
    { id: 'exceptions', label: 'Exceptions' },
  ]
  return (
    <div>
      <PageHeader
        eyebrow="People"
        title="Time & attendance setup"
        description="Shifts, holiday calendar, rosters, compensatory off credits and attendance exception workflows."
      />
      <div className="mb-4 flex flex-wrap gap-2">
        {tabs.map((item) => (
          <button key={item.id} type="button" className={tab === item.id ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(item.id)}>{item.label}</button>
        ))}
      </div>
      {tab === 'shifts' && (
        <ResourcePage
          eyebrow="Time"
          title="Shifts"
          description="Shift definitions with timezone, grace and unpaid break rules."
          endpoint="/hr/shifts"
          permission="hr.attendance"
          createLabel="New shift"
          canDelete={false}
          emptyIcon={CalendarCheck}
          columns={[
            { key: 'code', label: 'Shift', render: (row) => <Primary title={row.code} subtitle={row.name} /> },
            { key: 'start_time', label: 'Start' },
            { key: 'end_time', label: 'End' },
            { key: 'timezone', label: 'Timezone' },
            { key: 'late_grace_minutes', label: 'Grace (min)', align: 'right' },
            { key: 'active', label: 'Status', render: (row) => <Status value={row.active ? 'active' : 'inactive'} /> },
          ]}
          fields={[
            { name: 'code', label: 'Shift code', required: true },
            { name: 'name', label: 'Shift name', required: true },
            { name: 'start_time', label: 'Start time', type: 'time', default: '09:00', required: true },
            { name: 'end_time', label: 'End time', type: 'time', default: '18:00', required: true },
            { name: 'timezone', label: 'Timezone', default: 'Asia/Kolkata', required: true },
            { name: 'unpaid_break_minutes', label: 'Unpaid break (min)', type: 'number', default: 0 },
            { name: 'late_grace_minutes', label: 'Late grace (min)', type: 'number', default: 15 },
            { name: 'active', label: 'Active', type: 'checkbox', default: true },
          ]}
          editFields={[
            { name: 'name', label: 'Shift name', required: true },
            { name: 'start_time', label: 'Start time', type: 'time', required: true },
            { name: 'end_time', label: 'End time', type: 'time', required: true },
            { name: 'timezone', label: 'Timezone', required: true },
            { name: 'unpaid_break_minutes', label: 'Unpaid break (min)', type: 'number' },
            { name: 'late_grace_minutes', label: 'Late grace (min)', type: 'number' },
            { name: 'active', label: 'Active', type: 'checkbox' },
          ]}
        />
      )}
      {tab === 'holidays' && (
        <ResourcePage
          eyebrow="Time"
          title="Holiday calendar"
          description="Location-aware statutory and optional holidays used by leave and attendance."
          endpoint="/hr/holidays"
          permission="hr.attendance"
          createLabel="New holiday"
          canDelete={false}
          emptyIcon={CalendarDays}
          columns={[
            { key: 'name', label: 'Holiday', render: (row) => <Primary title={row.name} subtitle={row.location} /> },
            { key: 'holiday_date', label: 'Date', render: (row) => dateLabel(row.holiday_date) },
            { key: 'is_optional', label: 'Optional', render: (row) => <Status value={row.is_optional ? 'optional' : 'mandatory'} /> },
            { key: 'active', label: 'Status', render: (row) => <Status value={row.active ? 'active' : 'inactive'} /> },
          ]}
          fields={[
            { name: 'name', label: 'Holiday name', required: true },
            { name: 'holiday_date', label: 'Date', type: 'date', required: true },
            { name: 'location', label: 'Location', default: 'ALL' },
            { name: 'is_optional', label: 'Optional holiday', type: 'checkbox' },
            { name: 'active', label: 'Active', type: 'checkbox', default: true },
          ]}
        />
      )}
      {tab === 'rosters' && (
        <ResourcePage
          eyebrow="Time"
          title="Roster entries"
          description="Employee shift assignments, weekly offs and holiday overrides by date."
          endpoint="/hr/attendance/rosters"
          permission="hr.attendance"
          createLabel="New roster entry"
          canEdit={false}
          canDelete={false}
          columns={[
            { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
            { key: 'work_date', label: 'Date', render: (row) => dateLabel(row.work_date) },
            { key: 'shift_id', label: 'Shift', render: (row) => <Ref lookup="shifts" id={row.shift_id} /> },
            { key: 'is_week_off', label: 'Weekly off', render: (row) => (row.is_week_off ? 'Yes' : 'No') },
            { key: 'is_holiday', label: 'Holiday', render: (row) => (row.is_holiday ? 'Yes' : 'No') },
          ]}
          fields={[
            { name: 'employee_id', label: 'Employee', type: 'reference', lookup: 'employees', required: true },
            { name: 'work_date', label: 'Work date', type: 'date', default: 'today', required: true },
            { name: 'shift_id', label: 'Shift', type: 'reference', lookup: 'shifts' },
            { name: 'location', label: 'Location' },
            { name: 'is_week_off', label: 'Weekly off', type: 'checkbox' },
            { name: 'is_holiday', label: 'Holiday', type: 'checkbox' },
            { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
          ]}
        />
      )}
      {tab === 'comp-off' && (
        <ResourcePage
          eyebrow="Time"
          title="Comp-off credits"
          description="Overtime earned compensatory off credits with expiry dates."
          endpoint="/hr/attendance/comp-off-credits"
          permission="hr.attendance"
          createLabel="Credit comp-off"
          canEdit={false}
          canDelete={false}
          columns={[
            { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
            { key: 'worked_date', label: 'Worked on', render: (row) => dateLabel(row.worked_date) },
            { key: 'overtime_minutes', label: 'Overtime (min)', align: 'right', render: (row) => <Qty value={row.overtime_minutes} /> },
            { key: 'expires_on', label: 'Expires', render: (row) => dateLabel(row.expires_on) },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          ]}
          fields={[
            { name: 'employee_id', label: 'Employee', type: 'reference', lookup: 'employees', required: true },
            { name: 'worked_date', label: 'Worked date', type: 'date', default: 'today', required: true },
            { name: 'overtime_minutes', label: 'Overtime minutes', type: 'number', required: true },
            { name: 'expires_on', label: 'Expires on', type: 'date' },
            { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
          ]}
        />
      )}
      {tab === 'exceptions' && <AttendanceExceptionsPanel />}
    </div>
  )
}

function LeaveToolsPanel() {
  const [form, setForm] = useState({})
  const [mode, setMode] = useState('adjust')
  const [saving, setSaving] = useState(false)

  const submit = async () => {
    setSaving(true)
    try {
      if (mode === 'adjust') {
        await api.post('/hr/leave-balances/adjust', {
          employee_id: form.employee_id,
          leave_type: form.leave_type,
          financial_year: form.financial_year,
          days: form.days,
          notes: form.notes,
        })
        toast.success('Leave balance adjusted', 'Opening adjustment posted to the leave ledger.')
      } else if (mode === 'encashment') {
        await api.post('/hr/leave-encashments', {
          employee_id: form.employee_id,
          leave_type: form.leave_type,
          financial_year: form.financial_year,
          days: form.days,
          notes: form.notes,
        })
        toast.success('Leave encashed', 'Encashment deducted from the leave balance.')
      } else {
        await api.post('/hr/leave-carry-forward', {
          employee_id: form.employee_id,
          leave_type: form.leave_type,
          from_financial_year: form.financial_year,
          to_financial_year: form.to_financial_year,
          ...(form.days ? { days: form.days } : {}),
          notes: form.notes,
        })
        toast.success('Leave carried forward', 'Target financial year balance created.')
      }
      setForm({})
    } catch (error) {
      toast.error('Could not update leave balance', apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const fields = [
    { name: 'employee_id', label: 'Employee', type: 'reference', lookup: 'employees', required: true },
    { name: 'leave_type', label: 'Leave type', type: 'select', options: LEAVE_TYPES, default: 'casual', required: true },
    { name: 'financial_year', label: mode === 'carry' ? 'From financial year' : 'Financial year', default: '2026-27', required: true },
    ...(mode === 'carry'
      ? [{ name: 'to_financial_year', label: 'To financial year', default: '2027-28', required: true }]
      : [{ name: 'days', label: 'Days', type: 'number', required: true }]),
    ...(mode === 'adjust' ? [{ name: 'notes', label: 'Notes' }] : [{ name: 'notes', label: 'Notes' }]),
    ...(mode === 'carry' ? [{ name: 'days', label: 'Days (blank for eligible max)', type: 'number' }] : []),
  ]

  return (
    <div className="card max-w-3xl p-5">
      <div className="mb-4 flex flex-wrap gap-2">
        {[['adjust', 'Balance adjustment'], ['encashment', 'Leave encashment'], ['carry', 'Carry forward']].map(([id, label]) => (
          <button key={id} type="button" className={mode === id ? 'btn-primary' : 'btn-secondary'} onClick={() => { setMode(id); setForm({}) }}>{label}</button>
        ))}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {fields.map((field) => (
          <label key={field.name} className="text-xs font-semibold text-ink-soft">
            {field.label}
            {field.type === 'reference' ? (
              <input className="input mt-1.5" value={form[field.name] ?? ''} onChange={(event) => setForm((current) => ({ ...current, [field.name]: event.target.value }))} placeholder="Employee UUID" />
            ) : field.type === 'select' ? (
              <select className="input mt-1.5" value={form[field.name] ?? 'casual'} onChange={(event) => setForm((current) => ({ ...current, [field.name]: event.target.value }))}>
                {field.options.map((option) => <option key={option} value={option}>{option}</option>)}
              </select>
            ) : (
              <input type={field.type === 'number' ? 'number' : 'text'} className="input mt-1.5" value={form[field.name] ?? ''} onChange={(event) => setForm((current) => ({ ...current, [field.name]: event.target.value }))} />
            )}
          </label>
        ))}
      </div>
      <p className="mt-3 text-xs text-muted">Use the employee UUID from the employee directory when applying adjustments, encashment or carry-forward.</p>
      <div className="mt-4 flex justify-end">
        <button type="button" className="btn-primary" onClick={submit} disabled={saving}>{saving && <Spinner className="h-4 w-4" />}Apply</button>
      </div>
    </div>
  )
}

function LeaveCalendarPanel() {
  const [filters, setFilters] = useState({ start_date: isoMonthStart(), end_date: isoDatePlusDays(60) })
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await api.get('/hr/leave-calendar', { params: filters })
      setData(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load leave calendar.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  return (
    <div>
      <div className="card mb-4 flex flex-wrap items-end gap-3 p-4">
        <label className="text-xs font-semibold text-ink-soft">From<input type="date" className="input mt-1.5" value={filters.start_date} onChange={(event) => setFilters((current) => ({ ...current, start_date: event.target.value }))} /></label>
        <label className="text-xs font-semibold text-ink-soft">To<input type="date" className="input mt-1.5" value={filters.end_date} onChange={(event) => setFilters((current) => ({ ...current, end_date: event.target.value }))} /></label>
        <button type="button" className="btn-primary" onClick={load}>Load calendar</button>
      </div>
      {error && <div className="alert-error mb-4">{error}</div>}
      {loading ? <div className="card p-8 text-center"><Spinner className="mx-auto h-6 w-6" /></div> : (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="card p-4">
            <h3 className="mb-3 text-sm font-semibold">Team leave</h3>
            {data?.leaves?.length ? data.leaves.map((row) => (
              <div key={row.id} className="flex items-center justify-between border-b border-line/60 py-2 text-sm last:border-0">
                <div><p className="font-semibold">{row.employee_name || row.employee_id.slice(0, 8)}</p><p className="text-xs text-muted">{dateLabel(row.start_date)} → {dateLabel(row.end_date)} · {row.leave_type}</p></div>
                <Status value={row.status} />
              </div>
            )) : <p className="text-sm text-muted">No leave in this range.</p>}
          </div>
          <div className="card p-4">
            <h3 className="mb-3 text-sm font-semibold">Holidays</h3>
            {data?.holidays?.length ? data.holidays.map((row) => (
              <div key={row.id} className="flex items-center justify-between border-b border-line/60 py-2 text-sm last:border-0">
                <span>{row.name}</span><span className="text-xs text-muted">{dateLabel(row.holiday_date)}</span>
              </div>
            )) : <p className="text-sm text-muted">No holidays in this range.</p>}
          </div>
        </div>
      )}
    </div>
  )
}

export function LeaveAdminPage() {
  const [tab, setTab] = useState('policies')
  const tabs = [
    { id: 'policies', label: 'Policies' },
    { id: 'balances', label: 'Balances' },
    { id: 'ledger', label: 'Ledger' },
    { id: 'calendar', label: 'Team calendar' },
    { id: 'tools', label: 'Adjust / encash / carry' },
  ]
  return (
    <div>
      <PageHeader eyebrow="People" title="Leave administration" description="Accrual policies, balances, immutable ledger, team calendar, encashment and carry-forward." />
      <div className="mb-4 flex flex-wrap gap-2">
        {tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(item.id)}>{item.label}</button>)}
      </div>
      {tab === 'policies' && (
        <ResourcePage
          eyebrow="Leave"
          title="Leave policies"
          description="Applicability, accrual, carry-forward and encashment controls."
          endpoint="/hr/leave-policies"
          permission="hr.leavepolicy"
          createLabel="New leave policy"
          filters={[{ name: 'status', label: 'All statuses', options: ['draft', 'active', 'expired'] }]}
          columns={[
            { key: 'code', label: 'Policy', render: (row) => <Primary title={row.code} subtitle={row.leave_type} /> },
            { key: 'accrual_method', label: 'Accrual', render: (row) => <TypeBadge value={row.accrual_method} /> },
            { key: 'accrual_rate', label: 'Rate', align: 'right', render: (row) => <Qty value={row.accrual_rate} /> },
            { key: 'max_days', label: 'Max days', align: 'right', render: (row) => <Qty value={row.max_days} /> },
            { key: 'carry_forward_limit', label: 'CF limit', align: 'right', render: (row) => <Qty value={row.carry_forward_limit} /> },
            { key: 'encashment_allowed', label: 'Encash', render: (row) => (row.encashment_allowed ? 'Yes' : 'No') },
            { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          ]}
          fields={[
            { name: 'code', label: 'Policy code', required: true },
            { name: 'leave_type', label: 'Leave type', type: 'select', options: LEAVE_TYPES, default: 'casual', required: true },
            { name: 'applicable_from', label: 'Applicable from', type: 'date' },
            { name: 'accrual_method', label: 'Accrual method', type: 'select', options: ['monthly', 'quarterly', 'annual'], default: 'monthly' },
            { name: 'accrual_rate', label: 'Accrual rate', type: 'number', default: 1 },
            { name: 'max_days', label: 'Max days', type: 'number' },
            { name: 'carry_forward_limit', label: 'Carry-forward limit', type: 'number', default: 0 },
            { name: 'carry_forward_expiry_months', label: 'CF expiry months', type: 'number' },
            { name: 'encashment_allowed', label: 'Encashment allowed', type: 'checkbox' },
            { name: 'include_holidays', label: 'Include holidays in leave days', type: 'checkbox' },
            { name: 'pro_rate_joining', label: 'Prorate on joining', type: 'checkbox', default: true },
            { name: 'locations_json', label: 'Locations (JSON)', type: 'json' },
            { name: 'employment_types_json', label: 'Employment types (JSON)', type: 'json' },
            { name: 'status', label: 'Status', type: 'select', options: ['draft', 'active'], default: 'draft' },
          ]}
          rowActions={[
            {
              label: 'Accrue',
              icon: BadgeCheck,
              show: (row) => row.status === 'active',
              onClick: async (row, ctx) => {
                const fy = window.prompt('Financial year to accrue (YYYY-YY):', '2026-27')
                if (!fy) return
                try {
                  await api.post(`/hr/leave-policies/${row.id}/accrue`, {}, { params: { fy } })
                  toast.success('Leave accrued', `${row.code} accrued for ${fy}.`)
                  ctx.reload()
                } catch (error) {
                  toast.error('Could not accrue leave', apiErrorMessage(error))
                }
              },
            },
          ]}
        />
      )}
      {tab === 'balances' && (
        <ResourcePage
          eyebrow="Leave"
          title="Leave balances"
          description="Available, accrued, used, pending and adjustment days by employee and financial year."
          endpoint="/hr/leave-balances"
          permission="hr.leavebalance"
          fields={[]}
          canCreate={false}
          canEdit={false}
          canDelete={false}
          columns={[
            { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
            { key: 'leave_type', label: 'Type', render: (row) => <TypeBadge value={row.leave_type} /> },
            { key: 'financial_year', label: 'FY' },
            { key: 'opening', label: 'Opening', align: 'right', render: (row) => <Qty value={row.opening} /> },
            { key: 'accrued', label: 'Accrued', align: 'right', render: (row) => <Qty value={row.accrued} /> },
            { key: 'used', label: 'Used', align: 'right', render: (row) => <Qty value={row.used} /> },
            { key: 'pending', label: 'Pending', align: 'right', render: (row) => <Qty value={row.pending} /> },
            { key: 'available', label: 'Available', align: 'right', render: (row) => <Qty value={row.available} /> },
          ]}
        />
      )}
      {tab === 'ledger' && (
        <ResourcePage
          eyebrow="Leave"
          title="Leave ledger"
          description="Immutable leave transactions with balance after each entry."
          endpoint="/hr/leave-ledger"
          permission="hr.leaveledger"
          fields={[]}
          canCreate={false}
          canEdit={false}
          canDelete={false}
          columns={[
            { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
            { key: 'leave_type', label: 'Type', render: (row) => <TypeBadge value={row.leave_type} /> },
            { key: 'transaction_type', label: 'Transaction', render: (row) => <TypeBadge value={row.transaction_type} /> },
            { key: 'days', label: 'Days', align: 'right', render: (row) => <Qty value={row.days} /> },
            { key: 'balance_after', label: 'Balance after', align: 'right', render: (row) => <Qty value={row.balance_after} /> },
            { key: 'financial_year', label: 'FY' },
            { key: 'notes', label: 'Notes' },
            { key: 'created_at', label: 'Posted', render: (row) => dateLabel(row.created_at) },
          ]}
        />
      )}
      {tab === 'calendar' && <LeaveCalendarPanel />}
      {tab === 'tools' && <LeaveToolsPanel />}
    </div>
  )
}

const REPORT_TYPES = [
  'headcount',
  'attrition',
  'leave_liability',
  'payroll_summary',
  'recruitment_pipeline',
  'recruitment_adverse_impact',
  'attendance_summary',
]
const REGISTER_TYPES = ['pf', 'esi', 'tds', 'pt']

export function HrReportsPage() {
  const [reportType, setReportType] = useState('headcount')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const load = async (type = reportType) => {
    setLoading(true)
    setError(null)
    try {
      const response = await api.get(`/hr/reports/${type}`)
      setData(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load HR report.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load('headcount') }, [])

  const loadAdverseImpact = async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await api.get('/hr/analytics/adverse-impact')
      setData(response.data)
      setReportType('adverse_impact')
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load adverse-impact analytics.'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div>
      <PageHeader eyebrow="People" title="HR reports & analytics" description="Salary, headcount, attrition, leave liability, payroll and hiring pipeline reporting with adverse-impact monitoring." />
      <div className="card mb-4 flex flex-wrap items-end gap-3 p-4">
        <label className="text-xs font-semibold text-ink-soft">Report<select className="input mt-1.5" value={reportType} onChange={(event) => setReportType(event.target.value)}>{REPORT_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}</select></label>
        <button type="button" className="btn-primary" onClick={() => load()}><RefreshCw size={15} />Run report</button>
        <button type="button" className="btn-secondary" onClick={loadAdverseImpact}>Adverse-impact analytics</button>
      </div>
      {error && <div className="alert-error mb-4">{error}</div>}
      <div className="card p-5">
        {loading ? <div className="py-10 text-center"><Spinner className="mx-auto h-6 w-6" /></div> : data ? <JsonView value={data} /> : <p className="text-sm text-muted">Choose a report to begin.</p>}
      </div>
    </div>
  )
}

export function StatutoryRegistersPage() {
  const can = useAuth((state) => state.can)
  const [tab, setTab] = useState('register')
  const [registerType, setRegisterType] = useState('pf')
  const [period, setPeriod] = useState(isoToday().slice(0, 7))
  const [employeeId, setEmployeeId] = useState('')
  const [financialYear, setFinancialYear] = useState('2026-27')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const run = async () => {
    setLoading(true)
    setError(null)
    try {
      let response
      if (tab === 'register') {
        response = await api.get(`/hr/statutory/registers/${registerType}`, { params: { period } })
      } else if (tab === 'form16') {
        response = await api.get(`/hr/compliance/form16/${employeeId}/${financialYear}`)
      } else {
        response = await api.get(`/hr/statutory/gratuity/${employeeId}`)
      }
      setData(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load statutory report.'))
      setData(null)
    } finally {
      setLoading(false)
    }
  }

  if (!can('hr.compliance.read')) {
    return <EmptyState icon={ShieldCheck} title="Compliance access required" description="Ask an administrator for statutory compliance read permission." />
  }

  return (
    <div>
      <PageHeader eyebrow="Compliance" title="Statutory registers & filings" description="PF, ESI, TDS and PT registers, Form 16 summaries and gratuity liability inputs." />
      <div className="mb-4 flex flex-wrap gap-2">
        {[['register', 'Statutory register'], ['form16', 'Form 16'], ['gratuity', 'Gratuity']].map(([id, label]) => <button key={id} type="button" className={tab === id ? 'btn-primary' : 'btn-secondary'} onClick={() => { setTab(id); setData(null) }}>{label}</button>)}
      </div>
      <div className="card mb-4 flex flex-wrap items-end gap-3 p-4">
        {tab === 'register' && (
          <>
            <label className="text-xs font-semibold text-ink-soft">Register<select className="input mt-1.5" value={registerType} onChange={(event) => setRegisterType(event.target.value)}>{REGISTER_TYPES.map((value) => <option key={value} value={value}>{value.toUpperCase()}</option>)}</select></label>
            <label className="text-xs font-semibold text-ink-soft">Period (YYYY-MM)<input className="input mt-1.5" value={period} onChange={(event) => setPeriod(event.target.value)} /></label>
          </>
        )}
        {tab !== 'register' && (
          <>
            <label className="text-xs font-semibold text-ink-soft">Employee ID<input className="input mt-1.5" value={employeeId} onChange={(event) => setEmployeeId(event.target.value)} placeholder="Employee UUID" /></label>
            {tab === 'form16' && <label className="text-xs font-semibold text-ink-soft">Financial year<input className="input mt-1.5" value={financialYear} onChange={(event) => setFinancialYear(event.target.value)} /></label>}
          </>
        )}
        <button type="button" className="btn-primary" onClick={run} disabled={loading || (!employeeId && tab !== 'register')}>{loading && <Spinner className="h-4 w-4" />}Load</button>
      </div>
      {error && <div className="alert-error mb-4">{error}</div>}
      <div className="card p-5">{data ? <JsonView value={data} /> : <p className="text-sm text-muted">Select parameters and load a statutory report.</p>}</div>
    </div>
  )
}
