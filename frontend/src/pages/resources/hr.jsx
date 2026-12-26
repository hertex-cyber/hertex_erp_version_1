import { useEffect, useState } from 'react'
import { BadgeCheck, CalendarCheck, CalendarDays, ClipboardList, Download, FileText, RefreshCw, ShieldCheck, UserRound, Wallet, XCircle } from 'lucide-react'
import ResourcePage from '../../components/ResourcePage'
import { EmptyState, Modal, PageHeader, Spinner } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { Money, Primary, Qty, Ref, Status, TypeBadge } from '../../components/cells'
import { dateLabel } from '../../lib/format'
import { useAuth } from '../../store/auth'
import { toast } from '../../store/toast'

const EMPLOYMENT_TYPES = ['full_time', 'part_time', 'contract', 'intern']
const EMPLOYEE_STATUSES = ['draft', 'active', 'inactive', 'on_leave', 'notice_period', 'exited']
const EMPLOYEE_CREATE_STATUSES = ['draft', 'active']
const ATTENDANCE_STATUSES = [
  'missing',
  'punched',
  'present',
  'late',
  'half_day',
  'absent',
  'leave',
  'holiday',
  'exception',
  'resolved',
]
const LEAVE_TYPES = ['casual', 'sick', 'earned', 'unpaid', 'maternity', 'paternity']
const LEAVE_STATUSES = ['draft', 'pending', 'approved', 'rejected', 'cancelled', 'consumed']
const PAYROLL_STATUSES = ['draft', 'generating', 'review', 'processed', 'paid', 'closed', 'failed']
const REQUISITION_STATUSES = ['draft', 'approval_pending', 'approved', 'rejected', 'published', 'closed', 'on_hold']
const RULE_SET_STATUSES = ['draft', 'active', 'expired', 'rejected']
const REPORT_TYPES = ['pf', 'esi', 'tds', 'professional_tax']
const COMPLIANCE_STATUSES = ['draft', 'generated', 'reviewed', 'submitted', 'acknowledged', 'failed']
const OUTBOX_STATUSES = ['pending', 'published', 'failed', 'dead_letter']

export function EmployeesPage() {
  const fields = [
    { name: 'employee_code', label: 'Employee code', required: true },
    { name: 'first_name', label: 'First name', required: true },
    { name: 'last_name', label: 'Last name' },
    { name: 'email', label: 'Email', type: 'email' },
    { name: 'phone', label: 'Phone' },
    { name: 'designation', label: 'Designation' },
    { name: 'department_id', label: 'Department', type: 'reference', lookup: 'departments' },
    { name: 'employment_type', label: 'Employment type', type: 'select', options: EMPLOYMENT_TYPES, default: 'full_time' },
    { name: 'date_of_joining', label: 'Date of joining', type: 'date', default: 'today' },
    { name: 'date_of_birth', label: 'Date of birth', type: 'date' },
    { name: 'salary', label: 'Monthly salary', type: 'number', default: 0 },
    { name: 'bank_account', label: 'Bank account' },
    { name: 'status', label: 'Status', type: 'select', options: EMPLOYEE_CREATE_STATUSES, default: 'draft' },
    { name: 'address', label: 'Address', type: 'textarea', colSpan: 2 },
  ]
  const editFields = fields.filter((field) => !['employee_code', 'status'].includes(field.name))
  const can = useAuth((state) => state.can)

  const lifecycle = async (row, step, title, { reload }, body) => {
    try {
      await api.post(`/hr/employees/${row.id}/${step}`, body ?? {})
      toast.success(title, `${row.first_name} ${row.last_name ?? ''}`.trim())
      reload()
    } catch (error) {
      toast.error(`Could not ${step} employee`, apiErrorMessage(error))
    }
  }

  const exitEmployee = (row, ctx) => {
    const date = window.prompt('Exit date (YYYY-MM-DD):', new Date().toISOString().slice(0, 10))
    if (!date) return
    const exitReason = window.prompt('Reason for exit:') || null
    return lifecycle(row, 'exit', 'Employee exited', ctx, { date_of_exit: date, exit_reason: exitReason })
  }

  return (
    <ResourcePage
      eyebrow="People"
      title="Employees"
      description="Your team, their roles, compensation and employment status."
      endpoint="/hr/employees"
      permission="hr.employee"
      createLabel="New employee"
      searchPlaceholder="Search name, code, email…"
      rowActions={[
        {
          label: 'Activate employee',
          icon: BadgeCheck,
          tone: 'positive',
          show: (row) => can('hr.employee.update') && ['draft', 'inactive'].includes(row.status),
          onClick: (row, ctx) => lifecycle(row, 'activate', 'Employee activated', ctx),
        },
        {
          label: 'Deactivate employee',
          icon: XCircle,
          show: (row) => can('hr.employee.update') && !['exited', 'inactive'].includes(row.status),
          onClick: (row, ctx) => lifecycle(row, 'deactivate', 'Employee deactivated', ctx),
        },
        {
          label: 'Exit employee',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.employee.update') && row.status !== 'exited',
          onClick: exitEmployee,
        },
      ]}
      filters={[
        { name: 'status', label: 'All statuses', options: EMPLOYEE_STATUSES },
        { name: 'employment_type', label: 'All types', options: EMPLOYMENT_TYPES },
      ]}
      emptyIcon={UserRound}
      columns={[
        { key: 'first_name', label: 'Employee', render: (row) => <Primary title={`${row.first_name} ${row.last_name ?? ''}`.trim()} subtitle={row.employee_code} /> },
        { key: 'designation', label: 'Designation' },
        { key: 'department_id', label: 'Department', render: (row) => <Ref lookup="departments" id={row.department_id} /> },
        { key: 'employment_type', label: 'Type', render: (row) => <TypeBadge value={row.employment_type} /> },
        { key: 'date_of_joining', label: 'Joined', render: (row) => dateLabel(row.date_of_joining) },
        { key: 'salary', label: 'Salary', align: 'right', render: (row) => <Money value={row.salary} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
      ]}
      fields={fields}
      editFields={editFields}
    />
  )
}

export function DepartmentsPage() {
  return (
    <ResourcePage
      eyebrow="People"
      title="Departments"
      description="Teams and cost centres that organise the org chart."
      endpoint="/hr/departments"
      permission="hr.department"
      createLabel="New department"
      searchPlaceholder="Search departments…"
      columns={[
        { key: 'name', label: 'Department', render: (row) => <Primary title={row.name} subtitle={row.description || 'No description'} /> },
        { key: 'created_at', label: 'Created', render: (row) => dateLabel(row.created_at) },
        { key: 'is_active', label: 'Status', render: (row) => <Status value={row.is_active ? 'active' : 'inactive'} /> },
      ]}
      fields={[
        { name: 'name', label: 'Department name', required: true, colSpan: 2 },
        { name: 'description', label: 'Description', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function AttendancePage() {
  return (
    <ResourcePage
      eyebrow="People"
      title="Attendance"
      description="Daily check-ins, shifts and exceptions across the team."
      endpoint="/hr/attendance"
      permission="hr.attendance"
      createLabel="Mark attendance"
      filters={[{ name: 'status', label: 'All statuses', options: ATTENDANCE_STATUSES }]}
      emptyIcon={CalendarCheck}
      columns={[
        { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
        { key: 'work_date', label: 'Date', render: (row) => dateLabel(row.work_date) },
        { key: 'check_in', label: 'Check in', render: (row) => row.check_in ? String(row.check_in).slice(0, 5) : '—' },
        { key: 'check_out', label: 'Check out', render: (row) => row.check_out ? String(row.check_out).slice(0, 5) : '—' },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'notes', label: 'Notes' },
      ]}
      fields={[
        { name: 'employee_id', label: 'Employee', type: 'reference', lookup: 'employees', required: true },
        { name: 'work_date', label: 'Work date', type: 'date', default: 'today', required: true },
        { name: 'check_in', label: 'Check in', type: 'time' },
        { name: 'check_out', label: 'Check out', type: 'time' },
        { name: 'status', label: 'Status', type: 'select', options: ATTENDANCE_STATUSES, default: 'present', required: true },
        { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function LeavePage() {
  const can = useAuth((state) => state.can)

  const act = async (row, step, title, body, { reload }) => {
    try {
      await api.post(`/hr/leave-requests/${row.id}/${step}`, body ?? {})
      toast.success(title, `The leave request ${row.id.slice(0, 8)} was updated.`)
      reload()
    } catch (error) {
      toast.error(`Could not ${step} leave`, apiErrorMessage(error))
    }
  }

  const submit = (row, ctx) => act(row, 'submit', 'Leave submitted', undefined, ctx)
  const approve = (row, ctx) => act(row, 'approve', 'Leave approved', {}, ctx)
  const reject = (row, ctx) => {
    const reason = window.prompt('Reason for rejecting this leave request:')
    if (!reason) return
    return act(row, 'reject', 'Leave rejected', { reason }, ctx)
  }
  const cancel = (row, ctx) => {
    const reason = window.prompt('Reason for cancelling this leave request:')
    if (!reason) return
    return act(row, 'cancel', 'Leave cancelled', { reason }, ctx)
  }

  return (
    <ResourcePage
      eyebrow="People"
      title="Leave requests"
      description="Time-off requests with approval status and coverage."
      endpoint="/hr/leave-requests"
      permission="hr.leaverequest"
      createLabel="New leave request"
      filters={[
        { name: 'status', label: 'All statuses', options: LEAVE_STATUSES },
        { name: 'leave_type', label: 'All leave types', options: LEAVE_TYPES },
      ]}
      emptyIcon={CalendarDays}
      columns={[
        { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
        { key: 'leave_type', label: 'Type', render: (row) => <TypeBadge value={row.leave_type} /> },
        { key: 'start_date', label: 'From', render: (row) => dateLabel(row.start_date) },
        { key: 'end_date', label: 'To', render: (row) => dateLabel(row.end_date) },
        { key: 'days', label: 'Days', align: 'right', render: (row) => <Qty value={row.days} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
      ]}
      rowActions={[
        {
          label: 'Submit leave',
          icon: ClipboardList,
          show: (row) => can('hr.leaverequest.update') && row.status === 'draft',
          onClick: submit,
        },
        {
          label: 'Approve leave',
          icon: BadgeCheck,
          tone: 'positive',
          show: (row) => can('hr.leaverequest.update') && row.status === 'pending',
          onClick: approve,
        },
        {
          label: 'Reject leave',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.leaverequest.update') && row.status === 'pending',
          onClick: reject,
        },
        {
          label: 'Cancel leave',
          icon: XCircle,
          tone: 'danger',
          show: (row) => can('hr.leaverequest.update') && ['pending', 'approved'].includes(row.status),
          onClick: cancel,
        },
      ]}
      fields={[
        { name: 'employee_id', label: 'Employee', type: 'reference', lookup: 'employees', required: true },
        { name: 'leave_type', label: 'Leave type', type: 'select', options: LEAVE_TYPES, default: 'casual' },
        { name: 'start_date', label: 'Start date', type: 'date', default: 'today', required: true },
        { name: 'end_date', label: 'End date', type: 'date', default: 'today', required: true },
        { name: 'is_half_day', label: 'Half day', type: 'checkbox' },
        { name: 'half_day_part', label: 'Half day part', type: 'select', options: ['first_half', 'second_half'] },
        { name: 'reason', label: 'Reason', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function PayrollPage() {
  const can = useAuth((state) => state.can)
  const [payTarget, setPayTarget] = useState(null)
  const [paymentReference, setPaymentReference] = useState('')
  const [paying, setPaying] = useState(false)
  const [report, setReport] = useState(null)

  const loadReport = async (row, kind) => {
    try {
      const response = await api.get(
        kind === 'remittance'
          ? `/hr/payroll-runs/${row.id}/remittance`
          : `/hr/payroll-runs/${row.id}/cost-center-allocation`,
      )
      setReport({ title: kind === 'remittance' ? `Remittance · ${row.period}` : `Cost-centre allocation · ${row.period}`, data: response.data })
    } catch (error) {
      toast.error('Could not load payroll report', apiErrorMessage(error))
    }
  }

  const downloadBank = async (row) => {
    try {
      const response = await api.get(`/hr/payroll-runs/${row.id}/bank-export`, { responseType: 'blob' })
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = `payroll-bank-export-${row.period}.csv`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (error) {
      toast.error('Could not download bank export', apiErrorMessage(error))
    }
  }

  const action = async (row, step, title, { reload }, body) => {
    try {
      const config = step === 'pay' ? { headers: { 'Idempotency-Key': crypto.randomUUID() } } : undefined
      await api.post(`/hr/payroll-runs/${row.id}/${step}`, body, config)
      toast.success(title, `${row.period} is now ${title.toLowerCase()}.`)
      reload()
    } catch (error) {
      toast.error(`Could not ${step} payroll`, apiErrorMessage(error))
      throw error
    }
  }

  const openPay = (row, ctx) => {
    setPaymentReference('')
    setPayTarget({ row, reload: ctx.reload })
  }

  const submitPay = async () => {
    const reference = paymentReference.trim()
    if (!reference) {
      toast.error('Payment reference required', 'Enter the bank payment reference before recording payroll payment.')
      return
    }
    setPaying(true)
    try {
      await action(payTarget.row, 'pay', 'Paid', { reload: payTarget.reload }, { payment_reference: reference })
      setPayTarget(null)
    } catch {
      // Action already surfaced the error toast.
    } finally {
      setPaying(false)
    }
  }

  return (
    <>
      <ResourcePage
        eyebrow="People"
        title="Statutory payroll"
        description="Generate, review, finalize and pay monthly payroll. PF, ESI, TDS and PT come from effective-dated statutory rules and post to Finance."
        endpoint="/hr/payroll-runs"
        permission="hr.payrollrun"
        createLabel="New payroll run"
        canEdit={false}
        canDelete={false}
        filters={[{ name: 'status', label: 'All statuses', options: PAYROLL_STATUSES }]}
        emptyIcon={Wallet}
        columns={[
          { key: 'period', label: 'Period', render: (row) => <Primary title={row.period} subtitle={row.number || 'Not numbered'} /> },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          { key: 'employee_count', label: 'Employees', align: 'right', render: (row) => <Qty value={row.employee_count} /> },
          { key: 'total_gross', label: 'Gross', align: 'right', render: (row) => <Money value={row.total_gross} /> },
          { key: 'total_deductions', label: 'Deductions', align: 'right', render: (row) => <Money value={row.total_deductions} /> },
          { key: 'total_net', label: 'Net pay', align: 'right', render: (row) => <Money value={row.total_net} /> },
          { key: 'journal_entry_id', label: 'Ledger', render: (row) => row.journal_entry_id ? <span className="font-mono text-xs" title={row.journal_entry_id}>{row.journal_entry_id.slice(0, 8)}</span> : <TypeBadge value="not posted" /> },
        ]}
        rowActions={[
          { label: 'Generate', icon: BadgeCheck, show: (row) => can('hr.payroll.generate') && row.status === 'draft', onClick: (row, ctx) => action(row, 'generate', 'Generated', ctx) },
          { label: 'Finalize', icon: BadgeCheck, tone: 'positive', show: (row) => can('hr.payroll.finalize') && row.status === 'review', onClick: (row, ctx) => action(row, 'finalize', 'Finalized', ctx) },
          { label: 'Revert to draft', icon: ClipboardList, show: (row) => can('hr.payroll.generate') && row.status === 'review', onClick: (row, ctx) => action(row, 'revert', 'Reverted', ctx) },
          { label: 'Pay', icon: Wallet, tone: 'positive', show: (row) => can('hr.payroll.pay') && row.status === 'processed', onClick: openPay },
          { label: 'Close', icon: ClipboardList, show: (row) => can('hr.payroll.finalize') && row.status === 'paid', onClick: (row, ctx) => action(row, 'close', 'Closed', ctx) },
          { label: 'Bank CSV', icon: Download, show: (row) => ['processed', 'paid', 'closed'].includes(row.status), onClick: (row) => downloadBank(row) },
          { label: 'Remittance', icon: FileText, show: (row) => ['processed', 'paid', 'closed'].includes(row.status), onClick: (row) => loadReport(row, 'remittance') },
          { label: 'Cost allocation', icon: ClipboardList, show: (row) => ['processed', 'paid', 'closed'].includes(row.status), onClick: (row) => loadReport(row, 'allocation') },
        ]}
        fields={[
          { name: 'period', label: 'Period (YYYY-MM)', required: true, placeholder: '2026-11' },
          { name: 'rule_set_id', label: 'Statutory rule set', type: 'reference', lookup: 'statutoryRuleSets', required: true },
          { name: 'cut_off_date', label: 'Cut-off date', type: 'date' },
        ]}
      />
      <Modal
        open={Boolean(report)}
        onClose={() => setReport(null)}
        title={report?.title ?? 'Payroll report'}
        size="lg"
      >
        <pre className="max-h-[480px] overflow-auto rounded-xl bg-surface-2 p-4 text-xs text-ink-soft">
          {JSON.stringify(report?.data ?? {}, null, 2)}
        </pre>
      </Modal>
      <Modal
        open={Boolean(payTarget)}
        onClose={() => !paying && setPayTarget(null)}
        title="Record payroll payment"
        description={payTarget ? `Enter the bank payment reference for ${payTarget.row.period}.` : ''}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setPayTarget(null)} disabled={paying}>
              Cancel
            </button>
            <button type="button" className="btn-primary" onClick={submitPay} disabled={paying}>
              {paying && <Spinner className="h-4 w-4" />}
              Mark paid
            </button>
          </>
        }
      >
        <label className="text-xs font-semibold text-ink-soft" htmlFor="payroll-payment-reference">
          Payment reference
        </label>
        <input
          id="payroll-payment-reference"
          className="input mt-1.5"
          value={paymentReference}
          onChange={(event) => setPaymentReference(event.target.value)}
          placeholder="NEFT / bank batch reference"
        />
      </Modal>
    </>
  )
}

export function RecruitmentPage() {
  const can = useAuth((state) => state.can)

  const action = async (row, step, title, { reload }, body) => {
    try {
      const nextBody = body ?? (step === 'decision' ? {} : undefined)
      const config = step === 'decision' ? { params: { approve: 'true' } } : undefined
      await api.post(`/hr/requisitions/${row.id}/${step}`, nextBody, config)
      toast.success(title, `${row.role_title} is now ${title.toLowerCase()}.`)
      reload()
    } catch (error) {
      toast.error(`Could not ${step} requisition`, apiErrorMessage(error))
    }
  }

  return (
    <ResourcePage
      eyebrow="People"
      title="Hiring pipeline"
      description="Approve requisitions, publish roles and move candidates from application to onboarding."
      endpoint="/hr/recruitment/requisitions"
      permission="hr.recruitment"
      createLabel="New requisition"
      filters={[{ name: 'status', label: 'All statuses', options: REQUISITION_STATUSES }]}
      emptyIcon={ClipboardList}
      columns={[
        { key: 'role_title', label: 'Role', render: (row) => <Primary title={row.role_title} subtitle={row.number || 'Unnumbered'} /> },
        { key: 'headcount', label: 'Headcount', align: 'right', render: (row) => <Qty value={row.headcount} /> },
        { key: 'budget_min', label: 'Budget min', align: 'right', render: (row) => (row.budget_min != null ? <Money value={row.budget_min} /> : '—') },
        { key: 'budget_max', label: 'Budget max', align: 'right', render: (row) => (row.budget_max != null ? <Money value={row.budget_max} /> : '—') },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'created_at', label: 'Created', render: (row) => dateLabel(row.created_at) },
      ]}
      rowActions={[
        { label: 'Submit', icon: ClipboardList, show: (row) => can('hr.recruitment.update') && row.status === 'draft', onClick: (row, ctx) => action(row, 'submit', 'Submitted', ctx) },
        { label: 'Approve', icon: BadgeCheck, tone: 'positive', show: (row) => can('hr.recruitment.approve') && row.status === 'approval_pending', onClick: (row, ctx) => action(row, 'decision', 'Approved', ctx) },
        { label: 'Publish', icon: BadgeCheck, show: (row) => can('hr.recruitment.update') && row.status === 'approved', onClick: (row, ctx) => action(row, 'publish', 'Published', ctx) },
      ]}
      fields={[
        { name: 'role_title', label: 'Role title', required: true },
        { name: 'department_id', label: 'Department', type: 'reference', lookup: 'departments' },
        { name: 'headcount', label: 'Headcount', type: 'number', default: 1, required: true },
        { name: 'job_type', label: 'Job type', type: 'select', options: ['full_time', 'part_time', 'contract', 'intern'] },
        { name: 'location', label: 'Location' },
        { name: 'budget_min', label: 'Budget minimum', type: 'number' },
        { name: 'budget_max', label: 'Budget maximum', type: 'number' },
        { name: 'hiring_manager_id', label: 'Hiring manager', type: 'reference', lookup: 'employees' },
        { name: 'status', label: 'Status', type: 'select', options: ['draft'], default: 'draft' },
      ]}
    />
  )
}

export function PayslipsPage() {
  const [detail, setDetail] = useState(null)

  const showDetail = async (row) => {
    try {
      const response = await api.get(`/hr/payslips/${row.id}/detail`)
      setDetail(response.data)
    } catch (error) {
      toast.error('Could not load payslip', apiErrorMessage(error))
    }
  }

  const exportPayslip = async (row) => {
    try {
      const response = await api.get(`/hr/payslips/${row.id}/export`, { responseType: 'blob' })
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = `${row.payslip_number || row.id}.csv`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (error) {
      toast.error('Could not export payslip', apiErrorMessage(error))
    }
  }

  return (
    <>
    <ResourcePage
      eyebrow="People"
      title="Payslips"
      description="Generated payslips with statutory deductions and net pay."
      endpoint="/hr/payslips"
      permission="hr.payslip"
      readPermission="hr.payslip.read"
      canCreate={false}
      canEdit={false}
      canDelete={false}
      emptyIcon={Wallet}
      emptyTitle="No payslips generated"
      emptyDescription="Process a payroll run to generate payslips."
      columns={[
        { key: 'payslip_number', label: 'Payslip', render: (row) => <Primary title={row.payslip_number} subtitle={row.status} /> },
        { key: 'employee_id', label: 'Employee', render: (row) => <Ref lookup="employees" id={row.employee_id} /> },
        { key: 'gross', label: 'Gross', align: 'right', render: (row) => <Money value={row.gross} /> },
        { key: 'pf', label: 'PF', align: 'right', render: (row) => <Money value={row.pf} /> },
        { key: 'esi', label: 'ESI', align: 'right', render: (row) => <Money value={row.esi} /> },
        { key: 'tds', label: 'TDS', align: 'right', render: (row) => <Money value={row.tds} /> },
        { key: 'net_payable', label: 'Net payable', align: 'right', render: (row) => <Money value={row.net_payable} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'created_at', label: 'Created', render: (row) => dateLabel(row.created_at) },
      ]}
      fields={[]}
      rowActions={[
        { label: 'Detail', icon: FileText, onClick: (row) => showDetail(row) },
        { label: 'Export CSV', icon: Download, onClick: (row) => exportPayslip(row) },
      ]}
    />
    <Modal open={Boolean(detail)} onClose={() => setDetail(null)} title="Payslip detail" size="lg">
      <pre className="max-h-[480px] overflow-auto rounded-xl bg-surface-2 p-4 text-xs text-ink-soft">
        {JSON.stringify(detail ?? {}, null, 2)}
      </pre>
    </Modal>
    </>
  )
}


const isoToday = () => new Date().toISOString().slice(0, 10)
const isoMonthStart = () => `${isoToday().slice(0, 8)}01`
const isoDatePlusDays = (days) => {
  const date = new Date(`${isoToday()}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

function reportTotal(report) {
  const totals = report?.payload_json?.totals ?? {}
  return Object.values(totals).reduce((sum, value) => sum + Number(value || 0), 0)
}

async function downloadComplianceReport(report) {
  try {
    const response = await api.get(`/hr/compliance/reports/${report.id}/file`, { responseType: 'blob' })
    const url = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    link.download = `${report.report_type}_${report.period}.csv`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (error) {
    toast.error('Could not download report', apiErrorMessage(error))
  }
}

export function StatutoryRuleSetsPage() {
  const can = useAuth((state) => state.can)

  const activate = async (row, { reload }) => {
    try {
      await api.post(`/hr/statutory-rule-sets/${row.id}/activate`, {})
      toast.success('Rule set activated', `${row.code} is now the active rule set for ${row.financial_year}.`)
      reload()
    } catch (error) {
      toast.error('Could not activate rule set', apiErrorMessage(error))
    }
  }

  return (
    <ResourcePage
      eyebrow="Compliance"
      title="Statutory rule sets"
      description="Effective-dated PF, ESI, TDS and professional-tax rule sets with verification and compliance review."
      endpoint="/hr/statutory-rule-sets"
      permission="hr.statutoryruleset"
      createLabel="New rule set"
      searchPlaceholder="Search rule set code or financial year…"
      filters={[{ name: 'status', label: 'All statuses', options: RULE_SET_STATUSES }]}
      emptyIcon={ShieldCheck}
      columns={[
        { key: 'code', label: 'Rule set', render: (row) => <Primary title={row.code} subtitle={row.financial_year} /> },
        { key: 'state_code', label: 'State' },
        { key: 'effective_from', label: 'Effective from', render: (row) => dateLabel(row.effective_from) },
        { key: 'effective_to', label: 'Effective to', render: (row) => dateLabel(row.effective_to) },
        { key: 'compliance_reviewer', label: 'Reviewer' },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
      ]}
      rowActions={[
        {
          label: 'Activate rule set',
          icon: BadgeCheck,
          tone: 'positive',
          show: (row) => can('hr.statutory.manage') && row.status === 'draft',
          onClick: activate,
        },
      ]}
      fields={[
        { name: 'code', label: 'Rule set code', required: true, placeholder: 'IN-FY2026-27' },
        { name: 'financial_year', label: 'Financial year', required: true, placeholder: '2026-27' },
        { name: 'effective_from', label: 'Effective from', type: 'date', default: 'today', required: true },
        { name: 'effective_to', label: 'Effective to', type: 'date' },
        { name: 'state_code', label: 'State code', default: 'IN', required: true },
        { name: 'compliance_reviewer', label: 'Compliance reviewer' },
        { name: 'source_urls_json', label: 'Source URLs (JSON)', type: 'json', colSpan: 2 },
      ]}
    />
  )
}

export function ComplianceReportsPage() {
  const can = useAuth((state) => state.can)
  const [open, setOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [ruleSets, setRuleSets] = useState([])
  const [form, setForm] = useState({ report_type: 'pf', period: '', rule_set_id: '' })
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    api
      .get('/hr/statutory-rule-sets', { params: { size: 100 } })
      .then((response) => setRuleSets(response.data.items ?? response.data ?? []))
      .catch(() => setRuleSets([]))
  }, [open])

  const openGenerate = () => {
    setForm({ report_type: 'pf', period: isoToday().slice(0, 7), rule_set_id: '' })
    setOpen(true)
  }

  const generate = async () => {
    if (!form.period || !/^\d{4}-\d{2}$/.test(form.period)) {
      toast.error('Period required', 'Use the YYYY-MM format for the statutory period.')
      return
    }
    setSaving(true)
    try {
      await api.post('/hr/compliance/reports/generate', {
        report_type: form.report_type,
        period: form.period,
        ...(form.rule_set_id ? { rule_set_id: form.rule_set_id } : {}),
      })
      toast.success('Report generated', `${form.report_type.toUpperCase()} report for ${form.period} is ready.`)
      setOpen(false)
      setRefreshKey((key) => key + 1)
    } catch (error) {
      toast.error('Could not generate report', apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const runStep = async (row, step, { reload }, body, title) => {
    try {
      await api.post(`/hr/compliance/reports/${row.id}/${step}`, body ?? {})
      toast.success(title, `${row.report_type.toUpperCase()} report for ${row.period} updated.`)
      reload()
    } catch (error) {
      toast.error(`Could not ${step} report`, apiErrorMessage(error))
    }
  }

  const submit = (row, ctx) => {
    const reference = window.prompt('Filing acknowledgement / external reference:')
    if (!reference) return
    return runStep(row, 'submit', ctx, { external_reference: reference }, 'Report submitted')
  }

  const acknowledge = (row, ctx) => {
    const reference = window.prompt('Acknowledgement reference:')
    if (!reference) return
    return runStep(row, 'acknowledge', ctx, { acknowledgement_reference: reference }, 'Report acknowledged')
  }

  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="Compliance"
        title="Statutory reports"
        description="PF, ESI, TDS and professional-tax reports generated from finalized payroll, with CSV export and filing acknowledgement."
        endpoint="/hr/compliance-reports"
        permission="hr.compliancereport"
        fields={[]}
        canCreate={false}
        canEdit={false}
        canDelete={false}
        filters={[
          { name: 'report_type', label: 'All report types', options: REPORT_TYPES },
          { name: 'status', label: 'All statuses', options: COMPLIANCE_STATUSES },
        ]}
        emptyIcon={FileText}
        headerActions={
          can('hr.compliancereport.create') && (
            <button type="button" className="btn-primary" onClick={openGenerate}>
              Generate report
            </button>
          )
        }
        columns={[
          { key: 'report_type', label: 'Report', render: (row) => <Primary title={String(row.report_type).toUpperCase()} subtitle={row.period} /> },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          { key: 'total', label: 'Liability total', align: 'right', render: (row) => <Money value={reportTotal(row)} /> },
          { key: 'generated_at', label: 'Generated', render: (row) => dateLabel(row.generated_at) },
          { key: 'submitted_at', label: 'Submitted', render: (row) => dateLabel(row.submitted_at) },
          { key: 'acknowledgement_reference', label: 'Acknowledgement' },
        ]}
        rowActions={[
          {
            label: 'Review report',
            icon: BadgeCheck,
            show: (row) => can('hr.compliancereport.update') && row.status === 'generated',
            onClick: (row, ctx) => runStep(row, 'review', ctx, undefined, 'Report reviewed'),
          },
          {
            label: 'Submit report',
            icon: ClipboardList,
            show: (row) => can('hr.compliancereport.create') && row.status === 'reviewed',
            onClick: submit,
          },
          {
            label: 'Acknowledge report',
            icon: BadgeCheck,
            tone: 'positive',
            show: (row) => can('hr.compliance.read') && row.status === 'submitted',
            onClick: acknowledge,
          },
          {
            label: 'Download CSV',
            icon: Download,
            show: (row) => Boolean(row.payload_json),
            onClick: (row) => downloadComplianceReport(row),
          },
        ]}
      />
      <Modal
        open={open}
        onClose={() => !saving && setOpen(false)}
        title="Generate statutory report"
        description="Reports include only finalized payroll runs for the selected period."
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setOpen(false)} disabled={saving}>
              Cancel
            </button>
            <button type="button" className="btn-primary" onClick={generate} disabled={saving}>
              {saving && <Spinner className="h-4 w-4" />}
              Generate
            </button>
          </>
        }
      >
        <div className="space-y-4">
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="compliance-report-type">
              Report type
            </label>
            <select
              id="compliance-report-type"
              className="input mt-1.5"
              value={form.report_type}
              onChange={(event) => setForm((current) => ({ ...current, report_type: event.target.value }))}
            >
              {REPORT_TYPES.map((type) => (
                <option key={type} value={type}>{type.toUpperCase()}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="compliance-report-period">
              Period (YYYY-MM)
            </label>
            <input
              id="compliance-report-period"
              className="input mt-1.5"
              value={form.period}
              onChange={(event) => setForm((current) => ({ ...current, period: event.target.value }))}
              placeholder="2026-11"
            />
          </div>
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="compliance-report-rule-set">
              Rule set (optional)
            </label>
            <select
              id="compliance-report-rule-set"
              className="input mt-1.5"
              value={form.rule_set_id}
              onChange={(event) => setForm((current) => ({ ...current, rule_set_id: event.target.value }))}
            >
              <option value="">Effective rule set for period</option>
              {ruleSets.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.code} · {item.financial_year}
                </option>
              ))}
            </select>
          </div>
        </div>
      </Modal>
    </>
  )
}

export function StatutoryChallansPage() {
  const can = useAuth((state) => state.can)
  const [open, setOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [reports, setReports] = useState([])
  const [form, setForm] = useState({ rule_type: 'pf', period: '', report_id: '', amount: '' })
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    api
      .get('/hr/compliance-reports', { params: { size: 100 } })
      .then((response) => setReports(response.data.items ?? response.data ?? []))
      .catch(() => setReports([]))
  }, [open])

  const openCreate = () => {
    setForm({ rule_type: 'pf', period: isoToday().slice(0, 7), report_id: '', amount: '' })
    setOpen(true)
  }

  const createChallan = async () => {
    if (!form.period || !/^\d{4}-\d{2}$/.test(form.period)) {
      toast.error('Period required', 'Use the YYYY-MM format for the challan period.')
      return
    }
    setSaving(true)
    try {
      const body = { rule_type: form.rule_type, period: form.period }
      if (form.report_id) body.report_id = form.report_id
      if (form.amount) body.amount = form.amount
      await api.post('/hr/compliance/challans', body)
      toast.success('Challan created', `${form.rule_type.toUpperCase()} challan for ${form.period} is ready.`)
      setOpen(false)
      setRefreshKey((key) => key + 1)
    } catch (error) {
      toast.error('Could not create challan', apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const pay = async (row, { reload }) => {
    const reference = window.prompt('Bank / challan payment reference:')
    if (!reference) return
    try {
      await api.post(`/hr/compliance/challans/${row.id}/pay`, { external_reference: reference })
      toast.success('Challan paid', `${row.number || row.id.slice(0, 8)} remittance journal posted.`)
      reload()
    } catch (error) {
      toast.error('Could not pay challan', apiErrorMessage(error))
    }
  }

  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="Compliance"
        title="Statutory challans"
        description="Due-dated PF, ESI, TDS and professional-tax challans reconciled to report liabilities with remittance journals."
        endpoint="/hr/statutory-challans"
        permission="hr.statutorychallan"
        fields={[]}
        canCreate={false}
        canEdit={false}
        canDelete={false}
        filters={[
          { name: 'rule_type', label: 'All types', options: REPORT_TYPES },
          { name: 'status', label: 'All statuses', options: ['draft', 'paid', 'failed'] },
        ]}
        emptyIcon={Wallet}
        headerActions={
          can('hr.statutory.manage') && (
            <button type="button" className="btn-primary" onClick={openCreate}>
              Create challan
            </button>
          )
        }
        columns={[
          { key: 'rule_type', label: 'Challan', render: (row) => <Primary title={String(row.rule_type).toUpperCase()} subtitle={row.number || row.id.slice(0, 8)} /> },
          { key: 'period', label: 'Period' },
          { key: 'amount', label: 'Amount', align: 'right', render: (row) => <Money value={row.amount} /> },
          { key: 'due_date', label: 'Due date', render: (row) => dateLabel(row.due_date) },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          { key: 'payment_reference', label: 'Payment reference' },
          { key: 'journal_entry_id', label: 'Journal', render: (row) => row.journal_entry_id ? String(row.journal_entry_id).slice(0, 8) : '—' },
        ]}
        rowActions={[
          {
            label: 'Record payment',
            icon: BadgeCheck,
            tone: 'positive',
            show: (row) => can('hr.statutory.manage') && row.status !== 'paid',
            onClick: pay,
          },
        ]}
      />
      <Modal
        open={open}
        onClose={() => !saving && setOpen(false)}
        title="Create statutory challan"
        description="Link a generated compliance report to reconcile the challan amount against report liability."
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setOpen(false)} disabled={saving}>
              Cancel
            </button>
            <button type="button" className="btn-primary" onClick={createChallan} disabled={saving}>
              {saving && <Spinner className="h-4 w-4" />}
              Create
            </button>
          </>
        }
      >
        <div className="space-y-4">
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="challan-rule-type">
              Challan type
            </label>
            <select
              id="challan-rule-type"
              className="input mt-1.5"
              value={form.rule_type}
              onChange={(event) => setForm((current) => ({ ...current, rule_type: event.target.value }))}
            >
              {REPORT_TYPES.map((type) => (
                <option key={type} value={type}>{type.toUpperCase()}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="challan-period">
              Period (YYYY-MM)
            </label>
            <input
              id="challan-period"
              className="input mt-1.5"
              value={form.period}
              onChange={(event) => setForm((current) => ({ ...current, period: event.target.value }))}
              placeholder="2026-11"
            />
          </div>
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="challan-report">
              Linked compliance report
            </label>
            <select
              id="challan-report"
              className="input mt-1.5"
              value={form.report_id}
              onChange={(event) => setForm((current) => ({ ...current, report_id: event.target.value }))}
            >
              <option value="">Match by type and period</option>
              {reports.map((item) => (
                <option key={item.id} value={item.id}>
                  {String(item.report_type).toUpperCase()} · {item.period} · {item.status}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs font-semibold text-ink-soft" htmlFor="challan-amount">
              Amount (leave blank for linked report liability)
            </label>
            <input
              id="challan-amount"
              className="input mt-1.5"
              type="number"
              min="0"
              step="0.01"
              value={form.amount}
              onChange={(event) => setForm((current) => ({ ...current, amount: event.target.value }))}
            />
          </div>
        </div>
      </Modal>
    </>
  )
}

export function ComplianceCalendarView() {
  const can = useAuth((state) => state.can)
  const [filters, setFilters] = useState({ from: isoMonthStart(), to: isoDatePlusDays(90) })
  const [data, setData] = useState({ items: [] })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const load = async (active = filters) => {
    setLoading(true)
    setError(null)
    try {
      const response = await api.get('/hr/compliance/calendar', { params: active })
      setData(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load compliance calendar.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (can('hr.compliance.read')) load()
    else setLoading(false)
  }, [])

  if (!can('hr.compliance.read')) {
    return (
      <EmptyState
        title="You don’t have access to compliance"
        description="Ask an administrator for HR compliance read permission."
      />
    )
  }

  return (
    <>
      <PageHeader
        eyebrow="Compliance"
        title="Statutory calendar"
        description="Upcoming PF, ESI, TDS and professional-tax due dates with report and challan status."
        actions={
          <button type="button" className="btn-secondary" onClick={() => load()}>
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
        }
      />
      <div className="card mb-4 flex flex-wrap items-end gap-3 p-4">
        <div>
          <label className="text-xs font-semibold text-ink-soft" htmlFor="calendar-from">From</label>
          <input
            id="calendar-from"
            className="input mt-1.5"
            type="date"
            value={filters.from}
            onChange={(event) => setFilters((current) => ({ ...current, from: event.target.value }))}
          />
        </div>
        <div>
          <label className="text-xs font-semibold text-ink-soft" htmlFor="calendar-to">To</label>
          <input
            id="calendar-to"
            className="input mt-1.5"
            type="date"
            value={filters.to}
            onChange={(event) => setFilters((current) => ({ ...current, to: event.target.value }))}
          />
        </div>
        <button type="button" className="btn-primary" onClick={() => load()}>
          Apply range
        </button>
      </div>
      {error && <div className="alert-error mb-4">{error}</div>}
      {loading ? (
        <div className="card p-8 text-center"><Spinner className="mx-auto h-6 w-6" /></div>
      ) : data.items?.length ? (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-soft">
                <th className="px-4 py-3">Due date</th>
                <th className="px-4 py-3">Period</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Report</th>
                <th className="px-4 py-3">Challan</th>
                <th className="px-4 py-3 text-right">Amount</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={`${item.rule_type}-${item.period}`} className="border-b border-line/60 last:border-0">
                  <td className="px-4 py-3">{dateLabel(item.due_date)}</td>
                  <td className="px-4 py-3">{item.period}</td>
                  <td className="px-4 py-3"><TypeBadge value={item.rule_type} /></td>
                  <td className="px-4 py-3"><Status value={item.status} /></td>
                  <td className="px-4 py-3">{item.report_status ? <Status value={item.report_status} /> : '—'}</td>
                  <td className="px-4 py-3">{item.challan_status ? <Status value={item.challan_status} /> : '—'}</td>
                  <td className="px-4 py-3 text-right">{item.challan_amount ? <Money value={item.challan_amount} /> : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState
          icon={CalendarCheck}
          title="No statutory due dates in this range"
          description="Choose a wider date range to see upcoming filings."
        />
      )}
    </>
  )
}

export function CompliancePage() {
  const [tab, setTab] = useState('reports')
  const tabs = [
    { id: 'reports', label: 'Reports' },
    { id: 'challans', label: 'Challans' },
    { id: 'calendar', label: 'Due calendar' },
  ]
  return (
    <div>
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
      {tab === 'reports' && <ComplianceReportsPage />}
      {tab === 'challans' && <StatutoryChallansPage />}
      {tab === 'calendar' && <ComplianceCalendarView />}
    </div>
  )
}

export function HrOutboxPage() {
  const can = useAuth((state) => state.can)
  const [refreshKey, setRefreshKey] = useState(0)
  const [dispatching, setDispatching] = useState(false)

  const dispatch = async () => {
    setDispatching(true)
    try {
      const response = await api.post('/hr/outbox/dispatch', { limit: 100 })
      const result = response.data ?? {}
      toast.success('Outbox dispatched', `${result.published ?? 0} published, ${result.failed ?? 0} failed, ${result.dead_letter ?? 0} dead letter.`)
      setRefreshKey((key) => key + 1)
    } catch (error) {
      toast.error('Could not dispatch outbox', apiErrorMessage(error))
    } finally {
      setDispatching(false)
    }
  }

  const retry = async (row, { reload }) => {
    try {
      await api.post(`/hr/outbox/${row.id}/retry`, {})
      toast.success('Event queued for retry', row.event_name)
      reload()
    } catch (error) {
      toast.error('Could not retry event', apiErrorMessage(error))
    }
  }

  return (
    <ResourcePage
      key={refreshKey}
      eyebrow="People"
      title="HR outbox"
      description="Durable events for payroll, leave, recruitment, statutory and onboarding integrations with dispatch and retry."
      endpoint="/hr/outbox"
      permission="hr.outbox"
      fields={[]}
      canCreate={false}
      canEdit={false}
      canDelete={false}
      searchPlaceholder="Search event name…"
      filters={[{ name: 'status', label: 'All statuses', options: OUTBOX_STATUSES }]}
      emptyIcon={ClipboardList}
      headerActions={
        can('hr.outbox.dispatch') && (
          <button type="button" className="btn-primary" onClick={dispatch} disabled={dispatching}>
            {dispatching && <Spinner className="h-4 w-4" />}
            Dispatch pending
          </button>
        )
      }
      columns={[
        { key: 'event_name', label: 'Event', render: (row) => <Primary title={row.event_name} subtitle={row.aggregate_type} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'attempts', label: 'Attempts', align: 'right' },
        { key: 'next_attempt_at', label: 'Next attempt', render: (row) => dateLabel(row.next_attempt_at) },
        { key: 'published_at', label: 'Published', render: (row) => dateLabel(row.published_at) },
        { key: 'last_error', label: 'Last error' },
      ]}
      rowActions={[
        {
          label: 'Retry event',
          icon: RefreshCw,
          tone: 'positive',
          show: (row) => can('hr.outbox.retry') && ['failed', 'dead_letter'].includes(row.status),
          onClick: retry,
        },
      ]}
    />
  )
}
