import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Award,
  Ban,
  BarChart3,
  Building2,
  CheckCircle2,
  Clock3,
  Contact as ContactIcon,
  ExternalLink,
  Handshake,
  Inbox,
  Layers,
  ListChecks,
  Mail,
  Map as MapIcon,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Target,
  ThumbsUp,
  Upload,
  Wallet,
  Workflow,
  XCircle,
} from 'lucide-react'
import ResourcePage from '../../components/ResourcePage'
import CsvImportModal from '../../components/CsvImportModal'
import { RemoteSelect } from '../../components/Form'
import { Money, Primary, Ref, Status, TypeBadge } from '../../components/cells'
import { api, apiErrorMessage } from '../../lib/api'
import { dateLabel, dateTimeLabel, num, pct } from '../../lib/format'
import { useAuth } from '../../store/auth'
import { toast } from '../../store/toast'
import { Avatar, Badge, EmptyState, KpiCard, LoadingBlock, Modal, PageHeader, SectionCard, Spinner } from '../../components/ui'

async function postAction(path, successTitle, successMessage, payload = {}) {
  try {
    await api.post(path, payload)
    toast.success(successTitle, successMessage)
    return true
  } catch (error) {
    toast.error('Could not complete action', apiErrorMessage(error))
    return false
  }
}

export function CompaniesPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Companies"
      description="Accounts, prospects and partners in your commercial universe."
      endpoint="/crm/companies"
      permission="crm.company"
      createLabel="New company"
      searchPlaceholder="Search companies, industries…"
      emptyIcon={Building2}
      emptyTitle="No companies yet"
      emptyDescription="Add your first account to start building a relationship map."
      columns={[
        { key: 'name', label: 'Company', render: (row) => <Primary title={row.name} subtitle={row.industry || 'No industry set'} /> },
        { key: 'city', label: 'Location', render: (row) => [row.city, row.state].filter(Boolean).join(', ') || '—' },
        { key: 'email', label: 'Email' },
        { key: 'phone', label: 'Phone' },
        { key: 'annual_revenue', label: 'Annual revenue', align: 'right', render: (row) => <Money value={row.annual_revenue} /> },
        { key: 'is_active', label: 'Status', render: (row) => <Status value={row.is_active ? 'active' : 'inactive'} /> },
      ]}
      fields={[
        { name: 'name', label: 'Company name', required: true, colSpan: 2 },
        { name: 'industry', label: 'Industry' },
        { name: 'website', label: 'Website', placeholder: 'https://' },
        { name: 'gstin', label: 'GSTIN' },
        { name: 'email', label: 'Email', type: 'email' },
        { name: 'phone', label: 'Phone' },
        { name: 'annual_revenue', label: 'Annual revenue', type: 'number', default: 0 },
        { name: 'city', label: 'City' },
        { name: 'state', label: 'State' },
        { name: 'country', label: 'Country', default: 'India' },
        { name: 'address', label: 'Address', type: 'textarea', colSpan: 2 },
        { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function ContactsPage() {
  const can = useAuth((state) => state.can)
  const [importOpen, setImportOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="Relationships"
        title="Contacts"
        description="The people behind every account, with channel preferences and notes."
        endpoint="/crm/contacts"
        permission="crm.contact"
        createLabel="New contact"
        searchPlaceholder="Search contacts…"
        emptyIcon={ContactIcon}
        emptyTitle="No contacts yet"
        headerActions={
          can('crm.import.create') ? (
            <button type="button" className="btn-secondary" onClick={() => setImportOpen(true)}>
              <Upload size={15} /> Import CSV
            </button>
          ) : null
        }
        columns={[
          { key: 'first_name', label: 'Contact', render: (row) => <Primary title={`${row.first_name} ${row.last_name ?? ''}`.trim()} subtitle={row.title || '—'} /> },
          { key: 'company_id', label: 'Company', render: (row) => <Ref lookup="companies" id={row.company_id} /> },
          { key: 'email', label: 'Email' },
          { key: 'phone', label: 'Phone' },
          { key: 'whatsapp_opt_in', label: 'WhatsApp', render: (row) => <Status value={row.whatsapp_opt_in ? 'active' : 'inactive'} /> },
          { key: 'created_at', label: 'Added', render: (row) => dateLabel(row.created_at) },
        ]}
        fields={[
          { name: 'company_id', label: 'Company', type: 'reference', lookup: 'companies' },
          { name: 'first_name', label: 'First name', required: true },
          { name: 'last_name', label: 'Last name' },
          { name: 'title', label: 'Job title' },
          { name: 'email', label: 'Email', type: 'email' },
          { name: 'phone', label: 'Phone' },
          { name: 'whatsapp_opt_in', label: 'WhatsApp opt-in', type: 'checkbox', help: 'Contact has consented to WhatsApp messages.' },
          { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
        ]}
      />
      <CsvImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Import contacts from CSV"
        description="Upload a CSV file or paste rows to create contacts in bulk. Existing contacts are matched by email or phone and skipped."
        columnsHelp="Supported columns: first_name, last_name, full_name or name, email, phone, title, company (matched to an existing company), company_id, whatsapp_opt_in, owner_id, notes."
        sampleCsv={'first_name,last_name,email,phone,title,company,whatsapp_opt_in,notes\nNeha,Shah,neha@auroraboutique.in,+919845011223,Buyer,Aurora Boutique Pvt Ltd,true,Imported from expo\nRohit,Verma,rohit@example.com,+919900112233,Sales Manager,Threadline,false,Follow up next week'}
        previewRequest={async (rows, filename) => (await api.post('/crm/intake/contacts/preview', { filename, rows })).data}
        commitRequest={async (rows, filename) => (await api.post('/crm/intake/contacts/import', { filename, rows })).data}
        successMessage={(result) => `${result.created_count ?? 0} contact(s) imported, ${result.duplicate_count ?? 0} duplicate(s) skipped, ${result.invalid_count ?? 0} invalid.`}
        onImported={() => setRefreshKey((key) => key + 1)}
      />
    </>
  )
}

const LEAD_SOURCES = ['manual', 'whatsapp', 'instagram', 'facebook', 'website', 'referral', 'event', 'meta_lead_ads']
const LEAD_STATUSES = ['new', 'contacted', 'qualified', 'proposal', 'negotiation', 'won', 'lost', 'converted']

export function LeadsPage() {
  const can = useAuth((state) => state.can)
  const [scoreLead, setScoreLead] = useState(null)
  const [scoreData, setScoreData] = useState(null)
  const [scoreLoading, setScoreLoading] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)

  const openScore = async (row) => {
    setScoreLead(row)
    setScoreData(null)
    setScoreLoading(true)
    try {
      const { data } = await api.get(`/crm/leads/${row.id}/score-explanation`)
      setScoreData(data)
    } catch (error) {
      toast.error('Could not load score explanation', apiErrorMessage(error))
    } finally {
      setScoreLoading(false)
    }
  }

  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="Relationships"
        title="Leads"
        description="Capture intent early, score it, and keep the next follow-up visible."
        endpoint="/crm/leads"
        permission="crm.lead"
        createLabel="New lead"
        searchPlaceholder="Search leads, companies…"
        emptyIcon={Target}
        emptyTitle="No leads captured"
        headerActions={
          can('crm.import.create') ? (
            <button type="button" className="btn-secondary" onClick={() => setImportOpen(true)}>
              <Upload size={15} /> Import CSV
            </button>
          ) : null
        }
        filters={[
          { name: 'status', label: 'All statuses', options: LEAD_STATUSES },
          { name: 'source', label: 'All sources', options: LEAD_SOURCES },
        ]}
        columns={[
          { key: 'name', label: 'Lead', render: (row) => <Primary title={row.name} subtitle={row.company_name || row.email || '—'} /> },
          { key: 'source', label: 'Source', render: (row) => <TypeBadge value={row.source} /> },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          { key: 'score', label: 'Score', align: 'right', render: (row) => <span className="font-bold tabular-nums text-ink">{row.score ?? 0}<span className="ml-1 text-[10px] font-semibold text-muted">{row.score_grade || ''}</span></span> },
          { key: 'estimated_value', label: 'Est. value', align: 'right', render: (row) => <Money value={row.estimated_value} /> },
          { key: 'next_follow_up', label: 'Next follow-up', render: (row) => dateLabel(row.next_follow_up) },
          { key: 'whatsapp_opt_in', label: 'WhatsApp', render: (row) => <Status value={row.consent_source ? 'verified' : row.whatsapp_opt_in ? 'active' : 'inactive'} /> },
        ]}
        fields={[
          { name: 'name', label: 'Lead name', required: true, colSpan: 2 },
          { name: 'company_name', label: 'Company' },
          { name: 'owner_id', label: 'Owner', type: 'reference', lookup: 'users' },
          { name: 'email', label: 'Email', type: 'email' },
          { name: 'phone', label: 'Phone' },
          { name: 'source', label: 'Source', type: 'select', options: LEAD_SOURCES, default: 'manual', required: true },
          { name: 'status', label: 'Status', type: 'select', options: LEAD_STATUSES, default: 'new', required: true },
          { name: 'estimated_value', label: 'Estimated value', type: 'number', default: 0 },
          { name: 'next_follow_up', label: 'Next follow-up', type: 'date' },
          { name: 'whatsapp_opt_in', label: 'WhatsApp opt-in', type: 'checkbox' },
          { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
        ]}
        rowActions={[
          {
            label: 'Score explanation',
            icon: Sparkles,
            show: () => can('crm.score.read'),
            onClick: openScore,
          },
          {
            label: 'Rescore',
            icon: RefreshCw,
            show: () => can('crm.lead.rescore'),
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/leads/${row.id}/rescore`, 'Lead rescored', 'The score explanation has been refreshed.')) reload()
            },
          },
          {
            label: 'Convert',
            icon: Handshake,
            show: (row) => can('crm.lead.convert') && !row.converted_deal_id && !['won', 'lost', 'converted'].includes(row.status),
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/leads/${row.id}/convert`, 'Lead converted', 'A deal, company and contact were created.')) reload()
            },
          },
        ]}
      />
      <Modal
        open={Boolean(scoreLead)}
        onClose={() => setScoreLead(null)}
        title="Lead score explanation"
        description={scoreLead ? `${scoreLead.name} · explainable scoring` : ''}
        size="md"
      >
        {scoreLoading ? (
          <div className="flex items-center gap-2 py-8 text-sm text-muted">
            <Spinner className="h-4 w-4" /> Loading score explanation…
          </div>
        ) : scoreData ? (
          <div className="space-y-5">
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-xl border border-line p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Score</p>
                <p className="display mt-1 text-2xl font-semibold text-ink">{scoreData.score}</p>
              </div>
              <div className="rounded-xl border border-line p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Grade</p>
                <p className="display mt-1 text-2xl font-semibold text-ink">{scoreData.grade || '—'}</p>
              </div>
              <div className="rounded-xl border border-line p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Model</p>
                <p className="mt-2 text-xs font-semibold text-ink-soft">{scoreData.model_version || '—'}</p>
              </div>
            </div>
            <div>
              <h3 className="mb-2 text-sm font-bold text-ink">Top factors</h3>
              {scoreData.top_features?.length ? (
                <ul className="space-y-2">
                  {scoreData.top_features.map((feature, index) => (
                    <li key={index} className="flex items-center justify-between gap-3 rounded-lg border border-line px-3 py-2 text-xs">
                      <span className="font-semibold text-ink">{feature.label ?? feature.feature ?? feature.name ?? `Feature ${index + 1}`}</span>
                      <span className="tabular-nums text-muted">{feature.contribution ?? feature.points ?? feature.value ?? feature.weight ?? '—'}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-muted">No score factors recorded yet.</p>
              )}
            </div>
            <div>
              <h3 className="mb-2 text-sm font-bold text-ink">Score history</h3>
              <div className="space-y-2">
                {(scoreData.facts ?? []).map((fact) => (
                  <div key={fact.id} className="flex items-center justify-between gap-3 rounded-lg border border-line px-3 py-2 text-xs">
                    <span>{fact.model_version} · {fact.grade}</span>
                    <span className="font-bold text-ink">{fact.score}</span>
                    <span className="text-muted">{dateTimeLabel(fact.computed_at)}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <p className="py-6 text-sm text-muted">No explanation available.</p>
        )}
      </Modal>
      <CsvImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Import leads from CSV"
        description="Upload a CSV file or paste rows to create leads in bulk. Duplicate leads are detected by email, phone or external reference and skipped."
        columnsHelp="Supported columns: name, company_name, email, phone, source, estimated_value, whatsapp_opt_in, notes, utm_source, utm_medium, utm_campaign, external_ref."
        sampleCsv={'name,company_name,email,phone,source,estimated_value,whatsapp_opt_in,notes\nAarav Mehta,Threadline,aarav@threadline.in,+919876543210,referral,85000,true,Interested in festive collection\nSara Khan,Dapper Studio,sara@dapperstudio.in,+919812345678,website,42000,false,Requested a callback'}
        previewRequest={async (rows, filename) => (await api.post('/crm/intake/import/preview', { filename, rows, idempotency_key: crypto.randomUUID() })).data}
        commitRequest={async (rows, filename, preview) => (await api.post('/crm/intake/import/commit', { batch_id: preview.batch_id })).data}
        successMessage={(result) => `${result.committed_count ?? 0} lead(s) imported.`}
        onImported={() => setRefreshKey((key) => key + 1)}
      />
    </>
  )
}

const DEAL_STAGES = ['qualification', 'proposal', 'negotiation', 'won', 'lost']

export function DealsPage() {
  const can = useAuth((state) => state.can)
  const [stages, setStages] = useState([])
  const [loseTarget, setLoseTarget] = useState(null)
  const [loseReason, setLoseReason] = useState('')
  const [losing, setLosing] = useState(false)

  useEffect(() => {
    let active = true
    api
      .get('/crm/stages', { params: { size: 200 } })
      .then(({ data }) => {
        if (active) setStages(Array.isArray(data) ? data : data.items ?? [])
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [])

  const nextStageFor = (row) => {
    const ordered = [...stages]
      .filter((stage) => stage.is_active !== false)
      .sort((left, right) => (left.sequence ?? 0) - (right.sequence ?? 0))
    const current =
      (row.stage_id && ordered.find((stage) => stage.id === row.stage_id)) ||
      ordered.find((stage) => stage.code === row.stage)
    if (!current) return null
    return ordered.find((stage) => (stage.sequence ?? 0) > (current.sequence ?? 0) && !stage.is_won && !stage.is_lost) ?? null
  }

  const confirmLose = async () => {
    if (!loseTarget || !loseReason.trim()) return
    setLosing(true)
    try {
      const row = loseTarget.row
      await api.post(`/crm/deals/${row.id}/lose`, { reason: loseReason.trim() })
      toast.success('Deal marked lost', 'The lost reason was recorded and the pipeline was updated.')
      loseTarget.reload?.()
      setLoseTarget(null)
      setLoseReason('')
    } catch (error) {
      toast.error('Could not mark deal lost', apiErrorMessage(error))
    } finally {
      setLosing(false)
    }
  }

  return (
    <>
      <ResourcePage
        eyebrow="Relationships"
        title="Deals"
        description="Pipeline by stage, value and confidence — the commercial forecast in one place."
        endpoint="/crm/deals"
        permission="crm.deal"
        createLabel="New deal"
        searchPlaceholder="Search deals…"
        emptyIcon={Handshake}
        emptyTitle="No deals in the pipeline"
        filters={[{ name: 'stage', label: 'All stages', options: DEAL_STAGES }]}
        columns={[
          { key: 'name', label: 'Deal', render: (row) => <Primary title={row.name} subtitle={row.expected_close_date ? `Closes ${dateLabel(row.expected_close_date)}` : 'No close date'} /> },
          { key: 'company_id', label: 'Company', render: (row) => <Ref lookup="companies" id={row.company_id} /> },
          { key: 'stage', label: 'Stage', render: (row) => <Status value={row.stage} /> },
          { key: 'amount', label: 'Amount', align: 'right', render: (row) => <Money value={row.amount} /> },
          { key: 'weighted_amount', label: 'Weighted', align: 'right', render: (row) => <Money value={row.weighted_amount} /> },
          { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
          { key: 'handoff_status', label: 'Sales handoff', render: (row) => <Status value={row.handoff_status || 'pending'} /> },
        ]}
        fields={[
          { name: 'name', label: 'Deal name', required: true, colSpan: 2 },
          { name: 'company_id', label: 'Company', type: 'reference', lookup: 'companies' },
          { name: 'contact_id', label: 'Primary contact', type: 'reference', lookup: 'contacts' },
          { name: 'lead_id', label: 'Source lead', type: 'reference', lookup: 'leads' },
          { name: 'owner_id', label: 'Owner', type: 'reference', lookup: 'users' },
          { name: 'stage', label: 'Stage', type: 'select', options: DEAL_STAGES, default: 'qualification', required: true },
          { name: 'amount', label: 'Amount', type: 'number', default: 0 },
          { name: 'probability', label: 'Probability %', type: 'number', default: 20, min: 0 },
          { name: 'expected_close_date', label: 'Expected close', type: 'date' },
          { name: 'next_step', label: 'Next step' },
          { name: 'next_step_due', label: 'Next step due', type: 'date' },
          { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
        ]}
        rowActions={[
          {
            label: 'Advance stage',
            icon: ArrowRight,
            show: (row) => can('crm.deal.advance') && !row.won_at && !row.lost_at && Boolean(nextStageFor(row)),
            onClick: async (row, { reload }) => {
              const next = nextStageFor(row)
              const payload = next.id ? { stage_id: next.id } : { stage: next.code }
              if (await postAction(`/crm/deals/${row.id}/advance`, 'Deal advanced', `Moved to ${next.name || next.code}.`, payload)) reload()
            },
          },
          {
            label: 'Mark won',
            icon: Award,
            show: (row) => can('crm.deal.win') && !row.won_at && !row.lost_at,
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/deals/${row.id}/win`, 'Deal won', 'The pipeline and lead status were updated.')) reload()
            },
          },
          {
            label: 'Mark lost',
            icon: Ban,
            tone: 'danger',
            show: (row) => can('crm.deal.lose') && !row.won_at && !row.lost_at,
            onClick: async (row, { reload }) => {
              setLoseReason('')
              setLoseTarget({ row, reload })
            },
          },
          {
            label: 'Handoff to Sales',
            icon: Send,
            show: (row) => can('crm.deal.handoff') && Boolean(row.won_at) && row.handoff_status !== 'completed',
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/deals/${row.id}/handoff`, 'Deal handed off', 'Customer and Sales handoff state updated.')) reload()
            },
          },
          {
            label: 'Reopen deal',
            icon: RefreshCw,
            show: (row) => can('crm.deal.reopen') && Boolean(row.won_at || row.lost_at),
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/deals/${row.id}/reopen`, 'Deal reopened', 'The deal is open again and commissions were reversed.')) reload()
            },
          },
        ]}
      />
      <Modal
        open={Boolean(loseTarget)}
        onClose={() => !losing && setLoseTarget(null)}
        title="Mark deal as lost"
        description={loseTarget ? `${loseTarget.row.name} will be closed as lost.` : ''}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setLoseTarget(null)} disabled={losing}>
              Cancel
            </button>
            <button type="button" className="btn-danger" onClick={confirmLose} disabled={losing || !loseReason.trim()}>
              {losing && <Spinner className="h-4 w-4" />}
              Mark lost
            </button>
          </>
        }
      >
        <label className="label" htmlFor="lose-reason">Lost reason *</label>
        <textarea
          id="lose-reason"
          className="input min-h-[100px] resize-y"
          value={loseReason}
          onChange={(event) => setLoseReason(event.target.value)}
          placeholder="Why did this deal not close?"
        />
      </Modal>
    </>
  )
}

const ACTIVITY_TYPES = ['task', 'call', 'meeting', 'email', 'note']
const RELATED_ENTITIES = ['company', 'contact', 'lead', 'deal', 'ticket', 'order']

export function ActivitiesPage() {
  const can = useAuth((state) => state.can)
  const [completeTarget, setCompleteTarget] = useState(null)
  const [outcome, setOutcome] = useState('')
  const [completing, setCompleting] = useState(false)

  const confirmComplete = async () => {
    if (!completeTarget || !outcome.trim()) return
    setCompleting(true)
    try {
      const row = completeTarget.row
      await api.post(`/crm/activities/${row.id}/complete`, { outcome: outcome.trim() })
      toast.success('Activity completed', 'Outcome, engagement timeline and lead score were updated.')
      completeTarget.reload?.()
      setCompleteTarget(null)
      setOutcome('')
    } catch (error) {
      toast.error('Could not complete activity', apiErrorMessage(error))
    } finally {
      setCompleting(false)
    }
  }

  return (
    <>
      <ResourcePage
        eyebrow="Relationships"
        title="Activities"
        description="Calls, meetings and follow-ups linked to the records that matter."
        endpoint="/crm/activities"
        permission="crm.activity"
        createLabel="New activity"
        searchPlaceholder="Search activities…"
        columns={[
          { key: 'subject', label: 'Activity', render: (row) => <Primary title={row.subject} subtitle={row.related_entity ? `${row.related_entity} · ${String(row.related_id ?? '').slice(0, 8)}` : 'General'} /> },
          { key: 'activity_type', label: 'Type', render: (row) => <TypeBadge value={row.activity_type} /> },
          { key: 'due_at', label: 'Due', render: (row) => (row.due_at ? new Date(row.due_at).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—') },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status || (row.completed ? 'completed' : 'planned')} /> },
          { key: 'outcome', label: 'Outcome', render: (row) => row.outcome || '—' },
          { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
        ]}
        fields={[
          { name: 'subject', label: 'Subject', required: true, colSpan: 2 },
          { name: 'activity_type', label: 'Type', type: 'select', options: ACTIVITY_TYPES, default: 'task' },
          { name: 'owner_id', label: 'Owner', type: 'reference', lookup: 'users' },
          { name: 'related_entity', label: 'Related to', type: 'select', options: RELATED_ENTITIES },
          { name: 'related_id', label: 'Related record ID', help: 'Paste the record UUID if linking to a specific entity.' },
          { name: 'due_at', label: 'Due at', type: 'datetime' },
          { name: 'completed', label: 'Completed', type: 'checkbox' },
          { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
        ]}
        rowActions={[
          {
            label: 'Complete activity',
            icon: CheckCircle2,
            tone: 'positive',
            show: (row) => can('crm.activity.complete') && !row.completed && row.status !== 'cancelled',
            onClick: (row, { reload }) => {
              setOutcome(row.outcome || '')
              setCompleteTarget({ row, reload })
            },
          },
          {
            label: 'Cancel activity',
            icon: XCircle,
            tone: 'danger',
            show: (row) => can('crm.activity.cancel') && !row.completed && row.status !== 'cancelled',
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/activities/${row.id}/cancel`, 'Activity cancelled', 'The activity was cancelled.')) reload()
            },
          },
          {
            label: 'Send reminder',
            icon: Clock3,
            show: (row) => can('crm.activity.remind') && !row.completed && row.status !== 'cancelled',
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/activities/${row.id}/remind`, 'Reminder queued', 'A reminder event was added to the outbox.')) reload()
            },
          },
        ]}
      />
      <Modal
        open={Boolean(completeTarget)}
        onClose={() => !completing && setCompleteTarget(null)}
        title="Complete activity"
        description={completeTarget ? completeTarget.row.subject : ''}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setCompleteTarget(null)} disabled={completing}>
              Cancel
            </button>
            <button type="button" className="btn-primary" onClick={confirmComplete} disabled={completing || !outcome.trim()}>
              {completing && <Spinner className="h-4 w-4" />}
              Complete activity
            </button>
          </>
        }
      >
        <label className="label" htmlFor="activity-outcome">Outcome *</label>
        <textarea
          id="activity-outcome"
          className="input min-h-[100px] resize-y"
          value={outcome}
          onChange={(event) => setOutcome(event.target.value)}
          placeholder="What happened and what is the next step?"
        />
      </Modal>
    </>
  )
}

export function InboxPage() {
  const can = useAuth((state) => state.can)
  const [threads, setThreads] = useState([])
  const [selectedKey, setSelectedKey] = useState('')
  const [channelFilter, setChannelFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [cursors, setCursors] = useState({})
  const [syncErrors, setSyncErrors] = useState([])
  const [syncSummary, setSyncSummary] = useState(null)
  const [loading, setLoading] = useState(true)
  const [syncing, setSyncing] = useState(false)
  const [replyBody, setReplyBody] = useState('')
  const [sendingReply, setSendingReply] = useState(false)
  const [error, setError] = useState('')
  const selectedKeyRef = useRef('')
  const chatScrollRef = useRef(null)
  const stickToLatestRef = useRef(true)

  const loadThreads = useCallback(async ({ showLoading = true } = {}) => {
    if (showLoading) setLoading(true)
    setError('')
    try {
      const { data } = await api.get('/crm/inbox/threads')
      setThreads(data.items ?? [])
      if (!selectedKeyRef.current && data.items?.length) {
        selectedKeyRef.current = data.items[0].conversation_key
        setSelectedKey(data.items[0].conversation_key)
      }
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      if (showLoading) setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadThreads()
  }, [loadThreads])

  useEffect(() => {
    let refreshInProgress = false
    const refreshVisibleInbox = async () => {
      if (document.visibilityState !== 'visible' || refreshInProgress) return
      refreshInProgress = true
      try {
        await loadThreads({ showLoading: false })
      } finally {
        refreshInProgress = false
      }
    }
    const intervalId = window.setInterval(refreshVisibleInbox, 5000)
    document.addEventListener('visibilitychange', refreshVisibleInbox)
    return () => {
      window.clearInterval(intervalId)
      document.removeEventListener('visibilitychange', refreshVisibleInbox)
    }
  }, [loadThreads])

  const filteredThreads = useMemo(() => {
    const query = search.trim().toLowerCase()
    return threads.filter((thread) => {
      if (channelFilter !== 'all' && thread.channel !== channelFilter) return false
      if (!query) return true
      return [
        thread.participant_name,
        thread.participant_id,
        thread.account_name,
        thread.latest_message,
      ].some((value) => String(value ?? '').toLowerCase().includes(query))
    })
  }, [channelFilter, search, threads])
  const selectedThread =
    filteredThreads.find((thread) => thread.conversation_key === selectedKey) ?? filteredThreads[0]

  useEffect(() => {
    const chatArea = chatScrollRef.current
    if (chatArea && stickToLatestRef.current) {
      chatArea.scrollTop = chatArea.scrollHeight
    }
  }, [selectedThread?.conversation_key, selectedThread?.messages?.at(-1)?.id])

  const syncConversations = async () => {
    setSyncing(true)
    setSyncErrors([])
    setSyncSummary(null)
    try {
      const { data } = await api.post('/crm/inbox/sync', { cursors })
      setCursors(data.next_cursors ?? {})
      const accounts = data.accounts ?? []
      const failedAccounts = accounts.filter((account) => account.error)
      const conversationCount = accounts.reduce(
        (total, account) => total + (account.conversations ?? 0),
        0,
      )
      setSyncErrors(failedAccounts)
      setSyncSummary(accounts)
      await loadThreads({ showLoading: false })
      const imported = (data.accounts ?? []).reduce(
        (total, account) => total + (account.messages_added ?? 0),
        0,
      )
      if (failedAccounts.length) {
        toast.error('Some accounts could not sync', `${failedAccounts.length} account(s) need attention.`)
      } else if (conversationCount === 0) {
        toast.success('Inbox checked', 'Meta returned no conversations for the connected accounts.')
      } else if (imported) {
        toast.success(
          'Chats synced',
          `${imported} new message${imported === 1 ? '' : 's'} imported.`,
        )
      } else {
        toast.success('Chats up to date', `Meta returned ${conversationCount} conversation(s); no new messages were found.`)
      }
    } catch (requestError) {
      setSyncSummary(null)
      toast.error('Could not sync chats', apiErrorMessage(requestError))
    } finally {
      setSyncing(false)
    }
  }

  const selectThread = (key) => {
    selectedKeyRef.current = key
    setSelectedKey(key)
    setReplyBody('')
    stickToLatestRef.current = true
  }

  const sendReply = async (event) => {
    event.preventDefault()
    if (!selectedThread || !replyBody.trim()) return

    setSendingReply(true)
    try {
      const { data } = await api.post('/crm/inbox/conversations/reply', {
        channel: selectedThread.channel,
        to: selectedThread.participant_id,
        account_id: selectedThread.account_id,
        conversation_key: selectedThread.conversation_key,
        body: replyBody.trim(),
      })
      if (data.status !== 'sent') {
        toast.error('Message not sent', data.detail || `The message status is ${data.status}.`)
        await loadThreads({ showLoading: false })
        return
      }
      setReplyBody('')
      toast.success('Reply sent', 'Your message was sent to the conversation.')
      await loadThreads({ showLoading: false })
    } catch (requestError) {
      toast.error('Could not send reply', apiErrorMessage(requestError))
    } finally {
      setSendingReply(false)
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Relationships"
        title="Unified inbox"
        description="New webhook messages appear automatically; sync to import older Meta conversations."
        actions={
          <button type="button" className="btn-secondary" onClick={syncConversations} disabled={syncing}>
            {syncing ? <Spinner className="h-4 w-4" /> : <RefreshCw size={15} />}
            {Object.keys(cursors).length ? 'Load more Meta chats' : 'Sync Meta chats'}
          </button>
        }
      />
      {syncErrors.length > 0 && (
        <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <p className="font-semibold">Some accounts could not be synced.</p>
          {syncErrors.map((account) => (
            <p key={account.account_id} className="mt-1">
              {account.account_name}: {account.error}
            </p>
          ))}
          <p className="mt-2 text-xs">
            Add the missing permission to the Login for Business configuration, reconnect Meta, then sync again.
            WhatsApp conversations appear when Meta delivers them to the configured webhook.
          </p>
        </div>
      )}
      {syncSummary?.length > 0 && syncErrors.length === 0 && (
        <div className="mb-4 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
          {syncSummary.reduce((total, account) => total + (account.conversations ?? 0), 0) === 0 ? (
            <>
              <p className="font-semibold">Meta returned no conversations for these accounts.</p>
              <p className="mt-1 text-xs leading-relaxed">
                Send a direct message to the connected Instagram account or Facebook Page from a different user, then sync again.
                Instagram message access must also be enabled under Connected tools.
              </p>
            </>
          ) : (
            <p>
              Meta returned {syncSummary.reduce((total, account) => total + (account.conversations ?? 0), 0)} conversation(s).
              If the list is empty, refresh the inbox.
            </p>
          )}
        </div>
      )}
      {error && (
        <div role="alert" className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          {error}
        </div>
      )}
      <div className="card overflow-hidden">
        <div className="grid min-h-[620px] lg:h-[calc(100vh-18rem)] lg:min-h-[620px] lg:grid-cols-[minmax(300px,360px)_minmax(0,1fr)]">
          <aside className="flex min-h-[520px] flex-col border-b border-line lg:min-h-0 lg:overflow-hidden lg:border-b-0 lg:border-r">
            <header className="border-b border-line px-5 py-4">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-lg font-semibold text-ink">Messages</h2>
                <span className="text-xs text-muted">{filteredThreads.length} chats</span>
              </div>
              <p className="mt-1 text-xs text-muted">Connected account conversations</p>
            </header>
            <div className="space-y-3 border-b border-line p-4">
              <input
                className="input w-full"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search"
                aria-label="Search conversations"
              />
              <div className="flex gap-2 overflow-x-auto pb-1" role="group" aria-label="Filter conversations by channel">
                {['all', 'facebook', 'instagram', 'whatsapp'].map((channel) => (
                  <button
                    key={channel}
                    type="button"
                    className={channelFilter === channel ? 'btn-primary shrink-0 !px-3 !py-1.5 text-xs' : 'btn-secondary shrink-0 !px-3 !py-1.5 text-xs'}
                    onClick={() => setChannelFilter(channel)}
                  >
                    {channel === 'all' ? 'All' : channel}
                  </button>
                ))}
              </div>
            </div>
            <div aria-label="Conversation list" className="min-h-0 max-h-[max(200px,60vh)] flex-1 overflow-y-auto overscroll-contain lg:max-h-none">
              {loading ? (
                <div className="flex items-center justify-center gap-2 px-4 py-10 text-sm text-muted">
                  <Spinner className="h-4 w-4" />
                  Loading chats…
                </div>
              ) : filteredThreads.length === 0 ? (
                <div className="px-5 py-10 text-center">
                  <Inbox className="mx-auto h-8 w-8 text-muted/60" />
                  <p className="mt-3 text-sm font-semibold text-ink">
                    {threads.length ? 'No matching chats' : 'No chats available'}
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-muted">
                    {threads.length
                      ? 'Try another channel or search term.'
                      : syncErrors.length
                        ? 'Meta has not granted access to one or more inboxes. Fix the permission above, reconnect, and sync again.'
                        : 'Sync Meta chats or wait for a new WhatsApp message to arrive through the webhook.'}
                  </p>
                </div>
              ) : (
                filteredThreads.map((thread) => {
                  const active = thread.conversation_key === selectedThread?.conversation_key
                  const person = thread.participant_name || thread.participant_id
                  return (
                    <button
                      key={thread.conversation_key}
                      type="button"
                      onClick={() => selectThread(thread.conversation_key)}
                      className={`flex w-full items-center gap-3 border-b border-line px-4 py-3.5 text-left transition ${
                        active ? 'bg-primary-soft/50' : 'hover:bg-surface-muted'
                      }`}
                    >
                      <Avatar name={person} size="md" className="h-12 w-12 text-sm" />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm font-semibold text-ink">{person}</span>
                          <span className="shrink-0 text-[10px] text-muted">
                            {dateLabel(thread.latest_message_at)}
                          </span>
                        </span>
                        <span className="mt-1 block truncate text-xs text-muted">
                          {thread.latest_message || 'Attachment or non-text message'}
                        </span>
                        <span className="mt-1 block truncate text-[10px] font-medium text-muted">
                          {thread.account_name} · {thread.channel}
                        </span>
                      </span>
                    </button>
                  )
                })
              )}
            </div>
          </aside>
          <section className="flex min-h-[520px] flex-col lg:min-h-0">
            {selectedThread ? (
              <>
                <header className="flex items-center justify-between gap-3 border-b border-line px-5 py-4">
                  <div className="flex min-w-0 items-center gap-3">
                    <Avatar
                      name={selectedThread.participant_name || selectedThread.participant_id}
                      size="md"
                    />
                    <div className="min-w-0">
                      <h2 className="truncate font-semibold text-ink">
                        {selectedThread.participant_name || selectedThread.participant_id}
                      </h2>
                      <p className="mt-1 truncate text-xs text-muted">
                        {selectedThread.account_name} · {selectedThread.channel}
                      </p>
                    </div>
                  </div>
                  <Status value={selectedThread.status} />
                </header>
                <div
                  ref={chatScrollRef}
                  aria-label="Chat messages"
                  className="min-h-[200px] max-h-[max(200px,60vh)] flex-1 space-y-3 overflow-y-auto overscroll-contain bg-surface-muted/30 p-4 sm:p-6 lg:max-h-none lg:min-h-0"
                  onScroll={(event) => {
                    const { scrollHeight, scrollTop, clientHeight } = event.currentTarget
                    stickToLatestRef.current = scrollHeight - scrollTop - clientHeight < 48
                  }}
                >
                  {selectedThread.messages.map((message) => {
                    const outgoing = message.direction === 'outbound'
                    return (
                      <div
                        key={message.id}
                        className={`flex ${outgoing ? 'justify-end' : 'justify-start'}`}
                      >
                        {!outgoing && (
                          <Avatar
                            name={selectedThread.participant_name || selectedThread.participant_id}
                            size="sm"
                            className="mr-2 mt-auto"
                          />
                        )}
                        <div
                          className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm shadow-sm sm:max-w-[70%] ${
                            outgoing
                              ? 'rounded-br-md bg-gradient-to-br from-fuchsia-600 via-purple-600 to-indigo-500 text-white'
                              : 'rounded-bl-md border border-line bg-surface text-ink'
                          }`}
                        >
                          <p className="whitespace-pre-wrap break-words">{message.body}</p>
                          {outgoing && message.delivery_status && message.delivery_status !== 'sent' && (
                            <p className="mt-2 text-[10px] font-medium text-amber-100">
                              Not sent · {message.delivery_status}
                            </p>
                          )}
                          <p className={`mt-2 text-[10px] ${outgoing ? 'text-white/75' : 'text-muted'}`}>
                            {outgoing ? selectedThread.account_name : selectedThread.participant_name || selectedThread.channel}
                            {' · '}
                            {dateTimeLabel(message.posted_at)}
                          </p>
                        </div>
                      </div>
                    )
                  })}
                </div>
                <footer className="border-t border-line px-5 py-3">
                  {can('crm.inbox.reply') ? (
                    <form onSubmit={sendReply} className="space-y-2">
                      <label className="sr-only" htmlFor="inbox-reply">Write a reply</label>
                      <div className="flex items-end gap-2">
                        <textarea
                          id="inbox-reply"
                          className="input min-h-[44px] flex-1 resize-y"
                          value={replyBody}
                          onChange={(event) => setReplyBody(event.target.value)}
                          placeholder={`Reply to ${selectedThread.participant_name || selectedThread.participant_id}…`}
                          maxLength={2000}
                          rows={2}
                          disabled={sendingReply}
                        />
                        <button
                          type="submit"
                          className="btn-primary shrink-0"
                          disabled={sendingReply || !replyBody.trim()}
                        >
                          {sendingReply ? <Spinner className="h-4 w-4" /> : <Send size={15} />}
                          Send
                        </button>
                      </div>
                      <p className="text-[11px] text-muted">
                        {selectedThread.channel === 'whatsapp'
                          ? 'WhatsApp replies require the customer’s opt-in.'
                          : 'Meta replies are available within 24 hours of the customer’s latest message.'}
                        {' · '}Showing {selectedThread.messages.length} of {selectedThread.message_count} messages.
                      </p>
                    </form>
                  ) : (
                    <p className="text-xs text-muted">
                      You do not have permission to reply. Showing {selectedThread.messages.length} of {selectedThread.message_count} messages.
                    </p>
                  )}
                </footer>
              </>
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
                <span className="flex h-16 w-16 items-center justify-center rounded-full border border-line text-primary">
                  <MessageSquare size={28} />
                </span>
                <h2 className="mt-4 text-lg font-semibold text-ink">Your messages</h2>
                <p className="mt-1 max-w-sm text-sm text-muted">
                  Select a conversation to view the chat. New messages will appear here after access is granted or a webhook receives them.
                </p>
              </div>
            )}
          </section>
        </div>
      </div>
    </>
  )
}

const CALL_STATUSES = ['scheduled', 'completed', 'missed', 'cancelled']

export function CallsPage() {
  const can = useAuth((state) => state.can)
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Calls"
      description="Record calls, attach transcripts and generate coachable assessments."
      endpoint="/crm/calls"
      permission="crm.call"
      createLabel="New call"
      searchPlaceholder="Search calls…"
      emptyIcon={MessageSquare}
      emptyTitle="No calls recorded"
      canDelete={false}
      filters={[{ name: 'status', label: 'All statuses', options: CALL_STATUSES }]}
      columns={[
        { key: 'external_call_id', label: 'Call', render: (row) => <Primary title={row.external_call_id || `${row.direction} call`} subtitle={row.provider} /> },
        { key: 'lead_id', label: 'Lead', render: (row) => <Ref lookup="leads" id={row.lead_id} /> },
        { key: 'contact_id', label: 'Contact', render: (row) => <Ref lookup="contacts" id={row.contact_id} /> },
        { key: 'direction', label: 'Direction', render: (row) => <TypeBadge value={row.direction} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'duration_seconds', label: 'Duration', render: (row) => (row.duration_seconds ? `${Math.round(row.duration_seconds / 60)}m` : '—') },
      ]}
      fields={[
        { name: 'lead_id', label: 'Lead', type: 'reference', lookup: 'leads' },
        { name: 'contact_id', label: 'Contact', type: 'reference', lookup: 'contacts' },
        { name: 'deal_id', label: 'Deal', type: 'reference', lookup: 'deals' },
        { name: 'provider', label: 'Provider', default: 'manual', required: true },
        { name: 'external_call_id', label: 'External call ID' },
        { name: 'direction', label: 'Direction', type: 'select', options: ['inbound', 'outbound'], default: 'outbound' },
        { name: 'status', label: 'Status', type: 'select', options: CALL_STATUSES, default: 'completed' },
        { name: 'duration_seconds', label: 'Duration (seconds)', type: 'number', default: 0 },
        { name: 'recording_ref', label: 'Recording reference' },
        { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
      ]}
      rowActions={[
        {
          label: 'Assess',
          icon: Sparkles,
          show: () => can('crm.call.assess'),
          onClick: async (row, { reload }) => {
            if (await postAction(`/crm/calls/${row.id}/assess`, 'Assessment generated', 'The coaching draft is ready for review.')) reload()
          },
        },
      ]}
    />
  )
}

export function CallAssessmentsPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Call assessments"
      description="Explainable coaching signals with human approval before they influence the CRM."
      endpoint="/crm/call-assessments"
      permission="crm.call"
      searchPlaceholder="Search assessments…"
      emptyIcon={Sparkles}
      emptyTitle="No assessments yet"
      canCreate={false}
      canEdit={false}
      canDelete={false}
      fields={[]}
      filters={[{ name: 'status', label: 'All statuses', options: ['draft', 'approved', 'rejected'] }]}
      columns={[
        { key: 'call_id', label: 'Call ID', render: (row) => <span className="font-mono text-xs">{String(row.call_id).slice(0, 8)}</span> },
        { key: 'score', label: 'Score', align: 'right', render: (row) => <span className="font-bold tabular-nums text-ink">{row.score}</span> },
        { key: 'summary', label: 'Summary', render: (row) => <span className="line-clamp-2">{row.summary}</span> },
        { key: 'next_best_action', label: 'Next action', render: (row) => <span className="line-clamp-2">{row.next_best_action}</span> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'reviewed_at', label: 'Reviewed', render: (row) => (row.reviewed_at ? dateLabel(row.reviewed_at) : '—') },
      ]}
    />
  )
}

export function SocialAccountsPage() {
  const can = useAuth((state) => state.can)
  const [accounts, setAccounts] = useState([])
  const [loading, setLoading] = useState(true)
  const [connecting, setConnecting] = useState(false)
  const [error, setError] = useState('')
  const [metaConfig, setMetaConfig] = useState(null)
  const [metaSaving, setMetaSaving] = useState(false)
  const [metaTesting, setMetaTesting] = useState(false)
  const [metaError, setMetaError] = useState('')
  const [metaNotice, setMetaNotice] = useState('')
  const [metaForm, setMetaForm] = useState({
    appId: '',
    appSecret: '',
    redirectUri: '',
    configId: '',
    webhookVerifyToken: '',
  })

  async function loadMetaConfig() {
    setMetaError('')
    try {
      const { data } = await api.get('/integrations/social/meta/config')
      setMetaConfig(data)
    } catch (requestError) {
      setMetaError(apiErrorMessage(requestError, 'Could not load Meta app configuration.'))
    }
  }

  useEffect(() => {
    if (!metaConfig) return
    setMetaForm({
      appId: metaConfig.app_id || '',
      appSecret: '',
      redirectUri: metaConfig.redirect_uri || metaConfig.suggested_redirect_uri || '',
      configId: metaConfig.config_id || '',
      webhookVerifyToken: '',
    })
  }, [metaConfig])

  const refresh = async () => {
    setLoading(true)
    setError('')
    try {
      const { data } = await api.get('/crm/social/accounts', { params: { page: 1, size: 100 } })
      setAccounts(data.items ?? data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Could not load connected social accounts.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refresh()
    loadMetaConfig()
    const params = new URLSearchParams(window.location.search)
    const status = params.get('connection')
    if (status) {
      if (status === 'success') {
        toast.success('Meta account connected', `${params.get('accounts') ?? 'Your'} social account(s) are ready in CRM.`)
      } else if (status === 'success_with_warning') {
        const warnings = new Set((params.get('warnings') ?? '').split(','))
        const details = []
        if (warnings.has('whatsapp_unavailable')) {
          details.push('WhatsApp assets were not available; check WhatsApp Business permissions in the Meta app.')
        }
        if (warnings.has('webhook_subscription')) {
          details.push('Some webhook subscriptions were rejected; check the Meta app webhook fields and permissions.')
        }
        toast.error(
          'Meta connected with limited access',
          details.join(' '),
        )
      } else if (status === 'no_assets') {
        toast.error('No eligible accounts found', 'Authorize a Facebook Page, linked Instagram professional account or WhatsApp Business phone number and try again.')
      } else if (status === 'already_connected') {
        toast.error('Account belongs to another workspace', 'Disconnect it from its current workspace before connecting it here.')
      } else if (status === 'cancelled') {
        toast.info('Connection cancelled', 'No social accounts were changed.')
      } else {
        toast.error('Could not connect Meta', 'Check the Meta app configuration and permissions, then try again.')
      }
      params.delete('connection')
      params.delete('accounts')
      params.delete('warnings')
      window.history.replaceState(null, '', `${window.location.pathname}${params.size ? `?${params}` : ''}`)
    }
  }, [])

  const connectMeta = async () => {
    setConnecting(true)
    try {
      const { data } = await api.get('/integrations/social/meta/connect')
      window.location.assign(data.authorization_url)
    } catch (requestError) {
      toast.error('Meta connection unavailable', apiErrorMessage(requestError))
      setConnecting(false)
    }
  }

  const saveMetaConfig = async (event) => {
    event.preventDefault()
    setMetaSaving(true)
    setMetaError('')
    setMetaNotice('')
    try {
      const payload = {
        app_id: metaForm.appId.trim(),
        redirect_uri: metaForm.redirectUri.trim(),
        config_id: metaForm.configId.trim(),
      }
      if (metaForm.appSecret.trim()) payload.app_secret = metaForm.appSecret.trim()
      if (metaForm.webhookVerifyToken.trim()) payload.webhook_verify_token = metaForm.webhookVerifyToken.trim()
      const { data } = await api.put('/integrations/social/meta/config', payload)
      setMetaConfig(data)
      setMetaNotice('Meta app credentials saved for this workspace.')
      toast.success('Meta app configured', 'Customer-owned Meta app credentials are encrypted and active.')
    } catch (requestError) {
      setMetaError(apiErrorMessage(requestError, 'Could not save Meta app configuration.'))
    } finally {
      setMetaSaving(false)
    }
  }

  const testMetaConfig = async () => {
    setMetaTesting(true)
    setMetaError('')
    setMetaNotice('')
    try {
      await api.post('/integrations/social/meta/config/validate', {})
      setMetaNotice('Meta app credentials were accepted by Meta.')
      toast.success('Meta app verified', 'Meta accepted the configured app credentials.')
    } catch (requestError) {
      setMetaError(apiErrorMessage(requestError, 'Meta app credentials could not be verified.'))
    } finally {
      setMetaTesting(false)
    }
  }

  const disconnect = async (account) => {
    try {
      await api.post(`/integrations/social/meta/accounts/${account.id}/disconnect`)
      toast.success('Account disconnected', `${account.display_name || account.channel} is no longer connected.`)
      await refresh()
    } catch (requestError) {
      toast.error('Could not disconnect account', apiErrorMessage(requestError))
    }
  }

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Relationships"
        title="Social accounts"
        description="Authorize Meta assets securely for lead capture, inbox sync and approved publishing."
        actions={
          <>
            <button type="button" className="btn-secondary" onClick={refresh} disabled={loading}>
              <RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> Refresh
            </button>
            {can('crm.socialaccount.create') && (
              <button type="button" className="btn-primary" onClick={connectMeta} disabled={connecting}>
                {connecting ? <Spinner className="h-4 w-4" /> : <Send size={15} />}
                Connect Meta account
              </button>
            )}
          </>
        }
      />
      {can('crm.socialaccount.create') && (
        <SectionCard
          title="Meta app configuration"
          description="Save this workspace's own Meta app so OAuth, webhook verification and connected assets stay isolated to this workspace."
          bodyClassName="p-5"
        >
          {metaError && <p role="alert" className="mb-3 text-sm text-rose-600">{metaError}</p>}
          {metaNotice && <p role="status" className="mb-3 text-xs font-semibold text-emerald-700">{metaNotice}</p>}
          {metaConfig && (
            <>
              <div className="mb-4 flex flex-wrap items-center gap-2 text-xs">
                <Badge tone={metaConfig.oauth_ready ? 'positive' : 'warning'}>
                  {metaConfig.oauth_ready ? 'OAuth ready' : 'OAuth incomplete'}
                </Badge>
                <Badge tone={metaConfig.webhook_ready ? 'positive' : 'warning'}>
                  {metaConfig.webhook_ready ? 'Webhook ready' : 'Webhook incomplete'}
                </Badge>
                <span className="text-muted">
                  Source: {metaConfig.source === 'tenant' ? 'Workspace app' : 'Not configured'}
                </span>
              </div>
              <div className="mb-4 grid gap-3 rounded-xl bg-surface-2 p-3 text-xs">
                <div>
                  <p className="font-semibold text-ink">OAuth redirect URI</p>
                  <code className="mt-1 block break-all rounded bg-white/60 p-2 text-[11px] text-ink-soft">{metaConfig.oauth_callback_url}</code>
                </div>
                <div>
                  <p className="font-semibold text-ink">Webhook callback URL</p>
                  <code className="mt-1 block break-all rounded bg-white/60 p-2 text-[11px] text-ink-soft">{metaConfig.webhook_url}</code>
                </div>
              </div>
            </>
          )}
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveMetaConfig}>
            <label className="text-xs font-semibold text-ink-soft">
              Meta app ID
              <input
                className="input mt-1"
                required
                autoComplete="off"
                value={metaForm.appId}
                onChange={(event) => setMetaForm((current) => ({ ...current, appId: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Meta app secret
              <input
                className="input mt-1"
                type="password"
                autoComplete="new-password"
                required={!metaConfig?.app_secret_configured || metaConfig?.source !== 'tenant'}
                placeholder={metaConfig?.app_secret_configured ? `Saved: ${metaConfig.app_secret_mask}` : 'Required for workspace app'}
                value={metaForm.appSecret}
                onChange={(event) => setMetaForm((current) => ({ ...current, appSecret: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              OAuth redirect URI
              <input
                className="input mt-1"
                required
                type="url"
                value={metaForm.redirectUri}
                onChange={(event) => setMetaForm((current) => ({ ...current, redirectUri: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Facebook Login config ID
              <input
                className="input mt-1"
                required
                autoComplete="off"
                value={metaForm.configId}
                onChange={(event) => setMetaForm((current) => ({ ...current, configId: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Webhook verify token
              <input
                className="input mt-1"
                type="password"
                autoComplete="new-password"
                required={!metaConfig?.webhook_verify_token_configured || metaConfig?.source !== 'tenant'}
                placeholder={metaConfig?.webhook_verify_token_configured ? `Saved: ${metaConfig.webhook_verify_token_mask}` : 'Required for workspace webhook'}
                value={metaForm.webhookVerifyToken}
                onChange={(event) => setMetaForm((current) => ({ ...current, webhookVerifyToken: event.target.value }))}
              />
            </label>
            <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
              <button type="submit" className="btn-primary" disabled={metaSaving}>
                {metaSaving ? <Spinner className="h-4 w-4" /> : null}
                Save Meta app
              </button>
              <button type="button" className="btn-secondary" disabled={!metaConfig?.oauth_ready || metaTesting} onClick={() => void testMetaConfig()}>
                {metaTesting ? <Spinner className="h-4 w-4" /> : null}
                Test Meta app
              </button>
              <span className="text-xs text-muted">Secrets are write-only and encrypted. Copy both callback URLs into the matching Meta app settings.</span>
            </div>
          </form>
        </SectionCard>
      )}
      {error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : loading ? (
        <LoadingBlock label="Loading connected accounts…" />
      ) : accounts.length ? (
        <SectionCard title="Connected channels" description="Tokens are encrypted by the backend and never shown here.">
          <div className="divide-y divide-line/70">
            {accounts.map((account) => (
              <div key={account.id} className="flex flex-wrap items-center justify-between gap-3 py-4 first:pt-0 last:pb-0">
                <div>
                  <Primary
                    title={account.display_name || account.external_account_id}
                    subtitle={`${account.channel} · ${account.external_account_id}`}
                  />
                </div>
                <div className="flex items-center gap-3">
                  <Status value={account.connected && account.is_active ? 'connected' : 'disconnected'} />
                  {can('crm.socialaccount.update') && account.connected && (
                    <button type="button" className="btn-secondary" onClick={() => disconnect(account)}>
                      Disconnect
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </SectionCard>
      ) : (
        <EmptyState
          icon={Send}
          title="No social accounts connected"
          description="Connect through Meta to authorize eligible Facebook Pages, linked Instagram professional accounts and WhatsApp Business phone numbers."
        />
      )}
      <p className="text-xs leading-relaxed text-muted">
        Meta may require app review and approved permissions for lead forms, messages and publishing. WhatsApp assets appear only when the Meta app has WhatsApp Business access.
      </p>
    </div>
  )
}

export function SocialPostsPage() {
  const can = useAuth((state) => state.can)
  const [accounts, setAccounts] = useState([])
  const [selectedAccountId, setSelectedAccountId] = useState('')
  const [feed, setFeed] = useState([])
  const [feedCursor, setFeedCursor] = useState(null)
  const [feedLoading, setFeedLoading] = useState(false)
  const [feedError, setFeedError] = useState('')
  const [likedPostIds, setLikedPostIds] = useState(() => new Set())
  const feedRequestRef = useRef(0)

  useEffect(() => {
    api.get('/crm/social/accounts', { params: { page: 1, size: 100 } })
      .then(({ data }) => {
        const connectedAccounts = (data.items ?? data).filter((account) => account.connected && account.is_active)
        setAccounts(connectedAccounts)
        setSelectedAccountId((current) => (
          connectedAccounts.some((account) => account.id === current)
            ? current
            : connectedAccounts[0]?.id || ''
        ))
      })
      .catch((requestError) => toast.error('Could not load social accounts', apiErrorMessage(requestError)))
  }, [])

  const loadFeed = useCallback(async (accountId, cursor = null, append = false) => {
    if (!accountId) return
    const requestId = ++feedRequestRef.current
    setFeedLoading(true)
    setFeedError('')
    try {
      const { data } = await api.get(`/crm/social/accounts/${accountId}/posts`, {
        params: { limit: 25, ...(cursor ? { after: cursor } : {}) },
      })
      if (requestId !== feedRequestRef.current) return
      setFeed((current) => (append ? [...current, ...(data.items ?? [])] : (data.items ?? [])))
      setFeedCursor(data.next_cursor ?? null)
    } catch (requestError) {
      if (requestId === feedRequestRef.current) {
        setFeedError(apiErrorMessage(requestError, 'Could not load posts from this account.'))
      }
    } finally {
      if (requestId === feedRequestRef.current) setFeedLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!selectedAccountId) {
      setFeed([])
      setFeedCursor(null)
      return undefined
    }
    setFeed([])
    setFeedCursor(null)
    void loadFeed(selectedAccountId)
    return () => {
      feedRequestRef.current += 1
    }
  }, [loadFeed, selectedAccountId])

  const selectedAccount = accounts.find((account) => account.id === selectedAccountId)

  return (
    <>
      <SectionCard
        title="Posts from connected accounts"
        description="Browse recent Facebook Page and Instagram professional-account posts. Instagram like counts are shown; Meta does not allow liking Instagram media through this API."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Connected social account"
              value={selectedAccountId}
              onChange={(event) => {
                setSelectedAccountId(event.target.value)
                setLikedPostIds(new Set())
              }}
              className="rounded-xl border border-line bg-surface px-3 py-2 text-xs font-semibold text-ink"
              disabled={!accounts.length}
            >
              {accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.display_name || account.channel} · {account.channel}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="inline-flex items-center gap-2 rounded-xl border border-line px-3 py-2 text-xs font-bold text-ink hover:bg-surface-muted disabled:opacity-50"
              onClick={() => loadFeed(selectedAccountId)}
              disabled={!selectedAccountId || feedLoading}
            >
              <RefreshCw size={14} className={feedLoading ? 'animate-spin' : ''} />
              Refresh
            </button>
          </div>
        }
      >
        {feedError && <p role="alert" className="border-b border-line px-5 py-3 text-xs text-danger">{feedError}</p>}
        {!accounts.length ? (
          <p className="p-5 text-sm text-muted">Connect a Facebook Page or Instagram professional account to view its posts.</p>
        ) : feedLoading && !feed.length ? (
          <LoadingBlock />
        ) : feedError && !feed.length ? (
          <p className="p-5 text-sm text-muted">The feed could not be loaded. Resolve the Meta error above, then refresh.</p>
        ) : !feed.length ? (
          <p className="p-5 text-sm text-muted">No posts were returned for this connected account.</p>
        ) : (
          <div className="grid grid-cols-2 gap-3 p-3 sm:grid-cols-3 sm:gap-4 sm:p-4 2xl:grid-cols-4">
            {feed.map((post) => (
              <article key={post.id} className="group overflow-hidden rounded-2xl border border-line bg-surface transition hover:-translate-y-0.5 hover:shadow-[var(--shadow-float)]">
                <div className="relative aspect-square overflow-hidden bg-surface-muted">
                  {post.media_url ? (
                    <img
                      src={post.media_url}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover transition duration-300 group-hover:scale-105"
                    />
                  ) : (
                    <div className="flex h-full items-center justify-center bg-gradient-to-br from-surface-muted to-surface-2 p-5 text-center text-xs font-semibold text-muted">
                      Text post · no media preview
                    </div>
                  )}
                  {post.media_type && (
                    <span className="absolute right-2 top-2 rounded-lg bg-ink/75 px-2 py-1 text-[9px] font-bold uppercase tracking-wide text-white">
                      {post.media_type.replaceAll('_', ' ')}
                    </span>
                  )}
                </div>
                <div className="space-y-3 p-3 sm:p-4">
                  <p className="line-clamp-3 min-h-[3.75rem] break-words text-xs leading-relaxed text-ink sm:text-sm">
                    {post.text || 'Media post'}
                  </p>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted sm:text-[11px]">
                    {post.created_at && <span>{dateTimeLabel(post.created_at)}</span>}
                    <span className="inline-flex items-center gap-1"><ThumbsUp size={12} />{post.like_count ?? 0}</span>
                    <span className="inline-flex items-center gap-1"><MessageSquare size={12} />{post.comment_count ?? 0}</span>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
                    {post.permalink ? (
                      <a href={post.permalink} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs font-bold text-primary hover:underline">
                        Open post <ExternalLink size={12} />
                      </a>
                    ) : <span />}
                    {selectedAccount?.channel === 'facebook' && can('crm.socialpost.publish') && (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-[10px] font-bold text-ink hover:bg-surface-muted disabled:opacity-50 sm:text-xs"
                        disabled={likedPostIds.has(post.id)}
                        onClick={async () => {
                          if (await postAction(
                            `/crm/social/accounts/${selectedAccountId}/posts/${encodeURIComponent(post.id)}/like`,
                            'Page liked post',
                            'The connected Facebook Page liked this post.',
                          )) {
                            setLikedPostIds((current) => new Set(current).add(post.id))
                          }
                        }}
                      >
                        <ThumbsUp size={13} />
                        {likedPostIds.has(post.id) ? 'Liked' : 'Like as Page'}
                      </button>
                    )}
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
        {feedCursor && (
          <div className="border-t border-line p-4 text-center">
            <button
              type="button"
              className="rounded-xl border border-line px-4 py-2 text-xs font-bold text-ink hover:bg-surface-muted disabled:opacity-50"
              onClick={() => loadFeed(selectedAccountId, feedCursor, true)}
              disabled={feedLoading}
            >
              {feedLoading ? 'Loading…' : 'Load more posts'}
            </button>
          </div>
        )}
      </SectionCard>
      <ResourcePage
        eyebrow="Relationships"
        title="Social publishing"
        description="Create drafts, approve them, then publish through an authorized Meta account."
        endpoint="/crm/social/posts"
        permission="crm.socialpost"
        createLabel="Create draft"
        canCreate={accounts.length > 0}
        searchPlaceholder="Search social posts…"
        emptyIcon={Send}
        emptyTitle="No social posts yet"
        canEdit={false}
        canDelete={false}
        fields={[
          {
            name: 'account_id',
            label: 'Connected account',
            type: 'select',
            options: accounts.map((account) => ({
              value: account.id,
              label: `${account.display_name || account.channel} · ${account.channel}`,
            })),
            required: true,
          },
          { name: 'body', label: 'Post text / caption', type: 'textarea', required: true, colSpan: 2 },
          {
            name: 'media_refs',
            label: 'Media URLs (JSON list)',
            type: 'json',
            default: '[]',
            placeholder: '["https://public.example/image.jpg"]',
            colSpan: 2,
            help: 'Facebook supports text or one public HTTPS image. Instagram supports one public HTTPS image with a caption. Drafts must be approved before publishing.',
          },
        ]}
        filters={[{ name: 'status', label: 'All statuses', options: ['draft', 'pending_approval', 'approved', 'published', 'failed'] }]}
        columns={[
          { key: 'body', label: 'Post', render: (row) => <Primary title={row.body} subtitle={row.scheduled_at ? `Scheduled ${dateLabel(row.scheduled_at)}` : 'No schedule'} /> },
          { key: 'account_id', label: 'Account', render: (row) => <span className="font-mono text-xs">{String(row.account_id).slice(0, 8)}</span> },
          { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
          { key: 'external_post_id', label: 'External post' },
          { key: 'published_at', label: 'Published', render: (row) => (row.published_at ? dateLabel(row.published_at) : '—') },
        ]}
        rowActions={[
          {
            label: 'Approve',
            icon: CheckCircle2,
            show: (row) => can('crm.socialpost.approve') && ['draft', 'pending_approval'].includes(row.status),
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/social/posts/${row.id}/approve`, 'Post approved', 'The post is ready to publish.')) reload()
            },
          },
          {
            label: 'Publish',
            icon: Send,
            show: (row) => can('crm.socialpost.publish') && ['approved', 'scheduled'].includes(row.status),
            onClick: async (row, { reload }) => {
              if (await postAction(`/crm/social/posts/${row.id}/publish`, 'Post published', 'The publish outcome was recorded.')) reload()
            },
          },
        ]}
      />
    </>
  )
}

export function PipelineReportPage() {
  const [report, setReport] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    api
      .get('/crm/reports/pipeline')
      .then(({ data }) => {
        if (active) setReport(data)
      })
      .catch((requestError) => {
        if (active) setError(apiErrorMessage(requestError, 'Unable to load the pipeline report.'))
      })
    return () => {
      active = false
    }
  }, [])

  return (
    <>
      <PageHeader
        eyebrow="Relationships"
        title="Pipeline report"
        description="Stage coverage and weighted forecast, derived from the live CRM pipeline."
      />
      {error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : !report ? (
        <LoadingBlock label="Loading pipeline report…" />
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <KpiCard label="Open deals" value={report.total} icon={Handshake} />
            <KpiCard label="Weighted value" value={<Money value={report.weighted_amount} />} icon={BarChart3} tone="gold" />
            <KpiCard label="Tracked stages" value={report.stages?.length ?? 0} icon={Target} tone="sky" />
          </div>
          <SectionCard title="Stage breakdown" description="Pipeline concentration by stage.">
            <div className="divide-y divide-line">
              {(report.stages ?? []).map((stage) => (
                <div key={stage.code ?? stage.stage ?? stage.name} className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-sm font-bold text-ink">{stage.name ?? stage.code ?? stage.stage}</p>
                    <p className="text-xs text-muted">{stage.count ?? 0} deals</p>
                  </div>
                  <Money value={stage.amount ?? stage.weighted_amount ?? 0} />
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function PipelineBoardPage() {
  const can = useAuth((state) => state.can)
  const [stages, setStages] = useState([])
  const [deals, setDeals] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [loseDeal, setLoseDeal] = useState(null)
  const [loseReason, setLoseReason] = useState('')
  const [losing, setLosing] = useState(false)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const [stageResponse, dealResponse] = await Promise.all([
        api.get('/crm/stages', { params: { size: 200 } }),
        api.get('/crm/deals', { params: { size: 200 } }),
      ])
      const stageRows = Array.isArray(stageResponse.data) ? stageResponse.data : stageResponse.data.items ?? []
      const dealRows = Array.isArray(dealResponse.data) ? dealResponse.data : dealResponse.data.items ?? []
      setStages(stageRows)
      setDeals(dealRows)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load the pipeline board.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const orderedStages = useMemo(() => {
    const active = stages
      .filter((stage) => stage.is_active !== false)
      .sort((left, right) => (left.sequence ?? 0) - (right.sequence ?? 0))
    if (active.length) return active
    return DEAL_STAGES.map((code, index) => ({
      id: code,
      code,
      name: code.charAt(0).toUpperCase() + code.slice(1),
      sequence: index,
      is_won: code === 'won',
      is_lost: code === 'lost',
    }))
  }, [stages])

  const grouped = useMemo(() => {
    const result = {}
    for (const stage of orderedStages) {
      result[stage.id ?? stage.code] = deals.filter(
        (deal) =>
          (stage.id && deal.stage_id === stage.id) ||
          (!deal.stage_id && deal.stage === stage.code) ||
          (deal.stage_id && stages.length === 0 && deal.stage === stage.code),
      )
    }
    return result
  }, [deals, orderedStages, stages.length])

  const totalValue = deals
    .filter((deal) => !deal.won_at && !deal.lost_at)
    .reduce((sum, deal) => sum + Number(deal.amount || 0), 0)

  const advanceDeal = async (deal, stage) => {
    const index = orderedStages.findIndex((item) => (item.id ?? item.code) === (stage.id ?? stage.code))
    const next = orderedStages.slice(index + 1).find((item) => !item.is_won && !item.is_lost)
    if (!next) {
      toast.info('No next stage', 'Configure another open stage in pipeline configuration.')
      return
    }
    const payload = stages.length ? { stage_id: next.id } : { stage: next.code }
    if (await postAction(`/crm/deals/${deal.id}/advance`, 'Deal advanced', `Moved to ${next.name || next.code}.`, payload)) load()
  }

  const markWon = async (deal) => {
    if (await postAction(`/crm/deals/${deal.id}/win`, 'Deal won', 'The pipeline and lead status were updated.')) load()
  }

  const confirmLose = async () => {
    if (!loseDeal || !loseReason.trim()) return
    setLosing(true)
    try {
      await api.post(`/crm/deals/${loseDeal.id}/lose`, { reason: loseReason.trim() })
      toast.success('Deal marked lost', 'The lost reason was recorded.')
      setLoseDeal(null)
      setLoseReason('')
      load()
    } catch (requestError) {
      toast.error('Could not mark deal lost', apiErrorMessage(requestError))
    } finally {
      setLosing(false)
    }
  }

  const handoffDeal = async (deal) => {
    if (await postAction(`/crm/deals/${deal.id}/handoff`, 'Deal handed off', 'Customer and Sales handoff state updated.')) load()
  }

  const reopenDeal = async (deal) => {
    if (await postAction(`/crm/deals/${deal.id}/reopen`, 'Deal reopened', 'The deal is open again and commissions were reversed.')) load()
  }

  return (
    <>
      <PageHeader
        eyebrow="Relationships"
        title="Pipeline board"
        description="Drag-free Kanban view of deals by configured stage, with commercial actions at hand."
      />
      {loading ? (
        <LoadingBlock label="Loading pipeline board…" />
      ) : error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-3">
            <KpiCard label="Open deals" value={deals.filter((deal) => !deal.won_at && !deal.lost_at).length} icon={Handshake} />
            <KpiCard label="Open pipeline value" value={<Money value={totalValue} />} icon={BarChart3} tone="gold" />
            <KpiCard label="Stages" value={orderedStages.length} icon={SlidersHorizontal} tone="sky" />
          </div>
          <div className="flex gap-4 overflow-x-auto pb-3">
            {orderedStages.map((stage) => {
              const stageDeals = grouped[stage.id ?? stage.code] ?? []
              const stageValue = stageDeals.reduce((sum, deal) => sum + Number(deal.amount || 0), 0)
              const stageIndex = orderedStages.findIndex((item) => (item.id ?? item.code) === (stage.id ?? stage.code))
              const hasNext = orderedStages.slice(stageIndex + 1).some((item) => !item.is_won && !item.is_lost)
              return (
                <div key={stage.id ?? stage.code} className="w-72 shrink-0 rounded-2xl border border-line bg-surface-2/60 p-3">
                  <div className="mb-3 flex items-start justify-between gap-2 px-1">
                    <div>
                      <p className="text-sm font-bold text-ink">{stage.name || stage.code}</p>
                      <p className="text-[11px] text-muted">{stageDeals.length} deals · <Money value={stageValue} /></p>
                    </div>
                    {stage.is_won && <Status value="won" />}
                    {stage.is_lost && <Status value="lost" />}
                  </div>
                  <div className="space-y-3">
                    {stageDeals.map((deal) => (
                      <article key={deal.id} className="card p-3">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-bold text-ink">{deal.name}</p>
                            <p className="mt-0.5 truncate text-[11px] text-muted"><Ref lookup="companies" id={deal.company_id} /></p>
                          </div>
                          <Money value={deal.amount} className="text-xs" />
                        </div>
                        <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-muted">
                          <Ref lookup="users" id={deal.owner_id} />
                          <span>{deal.expected_close_date ? dateLabel(deal.expected_close_date) : 'No close date'}</span>
                        </div>
                        <div className="mt-3 flex flex-wrap gap-1.5">
                          {!deal.won_at && !deal.lost_at && (
                            <>
                              {can('crm.deal.advance') && hasNext && (
                                <button type="button" className="btn-secondary px-2 py-1 text-[11px]" onClick={() => advanceDeal(deal, stage)}>
                                  <ArrowRight size={12} /> Advance
                                </button>
                              )}
                              {can('crm.deal.win') && (
                                <button type="button" className="btn-secondary px-2 py-1 text-[11px] text-emerald-700" onClick={() => markWon(deal)}>
                                  <Award size={12} /> Win
                                </button>
                              )}
                              {can('crm.deal.lose') && (
                                <button type="button" className="btn-secondary px-2 py-1 text-[11px] text-rose-600" onClick={() => { setLoseReason(''); setLoseDeal(deal) }}>
                                  <Ban size={12} /> Lose
                                </button>
                              )}
                            </>
                          )}
                          {deal.won_at && can('crm.deal.handoff') && deal.handoff_status !== 'completed' && (
                            <button type="button" className="btn-secondary px-2 py-1 text-[11px]" onClick={() => handoffDeal(deal)}>
                              <Send size={12} /> Handoff
                            </button>
                          )}
                          {(deal.won_at || deal.lost_at) && can('crm.deal.reopen') && (
                            <button type="button" className="btn-secondary px-2 py-1 text-[11px]" onClick={() => reopenDeal(deal)}>
                              <RefreshCw size={12} /> Reopen
                            </button>
                          )}
                        </div>
                      </article>
                    ))}
                    {!stageDeals.length && (
                      <p className="rounded-xl border border-dashed border-line px-3 py-6 text-center text-[11px] text-muted">No deals in this stage.</p>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}
      <Modal
        open={Boolean(loseDeal)}
        onClose={() => !losing && setLoseDeal(null)}
        title="Mark deal as lost"
        description={loseDeal ? loseDeal.name : ''}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setLoseDeal(null)} disabled={losing}>Cancel</button>
            <button type="button" className="btn-danger" onClick={confirmLose} disabled={losing || !loseReason.trim()}>
              {losing && <Spinner className="h-4 w-4" />}
              Mark lost
            </button>
          </>
        }
      >
        <label className="label" htmlFor="board-lose-reason">Lost reason *</label>
        <textarea
          id="board-lose-reason"
          className="input min-h-[100px] resize-y"
          value={loseReason}
          onChange={(event) => setLoseReason(event.target.value)}
          placeholder="Why did this deal not close?"
        />
      </Modal>
    </>
  )
}

export function PipelineConfigPage() {
  const [stages, setStages] = useState([])

  const ordered = () => [...stages].sort((left, right) => (left.sequence ?? 0) - (right.sequence ?? 0))

  const moveStage = async (row, direction, reload) => {
    const list = ordered()
    const index = list.findIndex((stage) => stage.id === row.id)
    const targetIndex = index + direction
    if (index < 0 || targetIndex < 0 || targetIndex >= list.length) return
    const next = [...list]
    const [item] = next.splice(index, 1)
    next.splice(targetIndex, 0, item)
    try {
      await api.post('/crm/stages/reorder', { stage_ids: next.map((stage) => stage.id) })
      toast.success('Pipeline order updated', 'Stage sequence was saved.')
      reload()
    } catch (error) {
      toast.error('Could not reorder stages', apiErrorMessage(error))
    }
  }

  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Pipeline configuration"
      description="Configure deal stages, probabilities and sequence used by the pipeline board and advance rules."
      endpoint="/crm/stages"
      permission="crm.stage"
      createLabel="New stage"
      searchPlaceholder="Search stages…"
      emptyIcon={SlidersHorizontal}
      emptyTitle="No stages configured"
      columns={[
        { key: 'sequence', label: 'Order', align: 'right', render: (row) => row.sequence },
        { key: 'name', label: 'Stage', render: (row) => <Primary title={row.name} subtitle={row.code} /> },
        { key: 'probability_default', label: 'Default probability', align: 'right', render: (row) => `${row.probability_default ?? 0}%` },
        { key: 'is_won', label: 'Closing role', render: (row) => <Status value={row.is_won ? 'won' : row.is_lost ? 'lost' : row.is_active === false ? 'inactive' : 'open'} /> },
      ]}
      fields={[
        { name: 'name', label: 'Stage name', required: true },
        { name: 'code', label: 'Stage code', required: true, help: 'Unique machine code, such as qualification.' },
        { name: 'sequence', label: 'Sequence', type: 'number', required: true, default: 0, min: 0 },
        { name: 'probability_default', label: 'Default probability %', type: 'number', default: 20, min: 0 },
        { name: 'is_won', label: 'Won stage', type: 'checkbox' },
        { name: 'is_lost', label: 'Lost stage', type: 'checkbox' },
      ]}
      onLoaded={(data) => setStages(Array.isArray(data) ? data : data.items ?? [])}
      rowActions={[
        {
          label: 'Move stage earlier',
          icon: ArrowUp,
          show: (row) => ordered().findIndex((stage) => stage.id === row.id) > 0,
          onClick: (row, { reload }) => moveStage(row, -1, reload),
        },
        {
          label: 'Move stage later',
          icon: ArrowDown,
          show: (row) => {
            const list = ordered()
            const index = list.findIndex((stage) => stage.id === row.id)
            return index >= 0 && index < list.length - 1
          },
          onClick: (row, { reload }) => moveStage(row, 1, reload),
        },
      ]}
    />
  )
}

export function WorkQueuePage() {
  const can = useAuth((state) => state.can)
  const [queue, setQueue] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [completeTarget, setCompleteTarget] = useState(null)
  const [outcome, setOutcome] = useState('')
  const [saving, setSaving] = useState(false)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const { data } = await api.get('/crm/activities/work-queue')
      setQueue(data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load the activity work queue.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const complete = async () => {
    if (!completeTarget || !outcome.trim()) return
    setSaving(true)
    try {
      await api.post(`/crm/activities/${completeTarget.id}/complete`, { outcome: outcome.trim() })
      toast.success('Activity completed', 'Outcome and engagement timeline were updated.')
      setCompleteTarget(null)
      setOutcome('')
      load()
    } catch (requestError) {
      toast.error('Could not complete activity', apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const cancel = async (activity) => {
    if (await postAction(`/crm/activities/${activity.id}/cancel`, 'Activity cancelled', 'The activity was cancelled.')) load()
  }

  const remind = async (activity) => {
    if (await postAction(`/crm/activities/${activity.id}/remind`, 'Reminder queued', 'A reminder event was added to the outbox.')) load()
  }

  const renderItems = (items, title, tone) => (
    <SectionCard title={title} description={`${items?.length ?? 0} activities need attention.`}>
      <div className="divide-y divide-line">
        {(items ?? []).map((activity) => (
          <div key={activity.id} className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="font-semibold text-ink">{activity.subject}</p>
              <p className="mt-0.5 text-xs text-muted">
                {activity.activity_type} · due {dateTimeLabel(activity.due_at)}
                {activity.related_entity ? ` · ${activity.related_entity} ${String(activity.related_id ?? '').slice(0, 8)}` : ''}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {can('crm.activity.complete') && (
                <button type="button" className="btn-secondary px-3 py-1.5 text-xs text-emerald-700" onClick={() => { setOutcome(activity.outcome || ''); setCompleteTarget(activity) }}>
                  <CheckCircle2 size={14} /> Complete
                </button>
              )}
              {can('crm.activity.remind') && (
                <button type="button" className="btn-secondary px-3 py-1.5 text-xs" onClick={() => remind(activity)}>
                  <Clock3 size={14} /> Remind
                </button>
              )}
              {can('crm.activity.cancel') && (
                <button type="button" className="btn-secondary px-3 py-1.5 text-xs text-rose-600" onClick={() => cancel(activity)}>
                  <XCircle size={14} /> Cancel
                </button>
              )}
            </div>
          </div>
        ))}
        {!items?.length && (
          <p className={`px-5 py-8 text-center text-sm ${tone === 'danger' ? 'text-emerald-700' : 'text-muted'}`}>Nothing here right now.</p>
        )}
      </div>
    </SectionCard>
  )

  return (
    <>
      <PageHeader
        eyebrow="Relationships"
        title="Activity work queue"
        description="Overdue and due-today follow-ups with one-click completion, reminders and cancellation."
      />
      {loading ? (
        <LoadingBlock label="Loading work queue…" />
      ) : error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-3">
            <KpiCard label="Overdue" value={queue?.overdue_count ?? 0} icon={Clock3} tone="gold" />
            <KpiCard label="Due today" value={queue?.due_today_count ?? 0} icon={ListChecks} tone="sky" />
            <KpiCard label="Total in queue" value={queue?.items?.length ?? 0} icon={Activity} />
          </div>
          {renderItems(queue?.overdue, 'Overdue activities', 'danger')}
          {renderItems(queue?.due_today, 'Due today', 'info')}
        </div>
      )}
      <Modal
        open={Boolean(completeTarget)}
        onClose={() => !saving && setCompleteTarget(null)}
        title="Complete activity"
        description={completeTarget?.subject}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setCompleteTarget(null)} disabled={saving}>Cancel</button>
            <button type="button" className="btn-primary" onClick={complete} disabled={saving || !outcome.trim()}>
              {saving && <Spinner className="h-4 w-4" />}
              Complete activity
            </button>
          </>
        }
      >
        <label className="label" htmlFor="queue-outcome">Outcome *</label>
        <textarea
          id="queue-outcome"
          className="input min-h-[100px] resize-y"
          value={outcome}
          onChange={(event) => setOutcome(event.target.value)}
          placeholder="What was the outcome and next step?"
        />
      </Modal>
    </>
  )
}

function groupDuplicates(rows) {
  const groups = new Map()
  for (const row of rows) {
    if (!row.dedupe_key) continue
    if (!groups.has(row.dedupe_key)) groups.set(row.dedupe_key, [])
    groups.get(row.dedupe_key).push(row)
  }
  return Array.from(groups.entries()).filter(([, items]) => items.length > 1)
}

export function DuplicatesPage() {
  const can = useAuth((state) => state.can)
  const [leadRows, setLeadRows] = useState([])
  const [contactRows, setContactRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [merging, setMerging] = useState(null)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const [leadResponse, contactResponse] = await Promise.all([
        api.get('/crm/leads/duplicates', { params: { size: 200 } }),
        api.get('/crm/contacts/duplicates', { params: { size: 200 } }),
      ])
      setLeadRows(leadResponse.data.items ?? [])
      setContactRows(contactResponse.data.items ?? [])
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load duplicates.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const merge = async (kind, primary, duplicates) => {
    setMerging(`${kind}:${primary.id}`)
    try {
      const row = primary
      for (const duplicate of duplicates) {
        const path = kind === 'leads' ? `/crm/leads/${row.id}/merge` : `/crm/contacts/${row.id}/merge`
        await api.post(path, { duplicate_id: duplicate.id })
      }
      toast.success('Duplicates merged', 'Records, activities and engagements were consolidated.')
      load()
    } catch (requestError) {
      toast.error('Could not merge duplicates', apiErrorMessage(requestError))
    } finally {
      setMerging(null)
    }
  }

  const renderGroups = (kind, groups, renderLabel, permission) => (
    <SectionCard title={kind === 'leads' ? 'Lead duplicates' : 'Contact duplicates'} description="Choose the record to keep; matching records are merged into it.">
      {groups.length ? (
        <div className="divide-y divide-line">
          {groups.map(([key, items]) => (
            <div key={key} className="space-y-3 px-5 py-4">
              <p className="font-mono text-[11px] text-muted">{key}</p>
              {items.map((item) => {
                const others = items.filter((other) => other.id !== item.id)
                return (
                  <div key={item.id} className="flex flex-col gap-3 rounded-xl border border-line p-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0">
                      <p className="font-semibold text-ink">{renderLabel(item)}</p>
                      <p className="mt-0.5 text-xs text-muted">{[item.email, item.phone].filter(Boolean).join(' · ') || 'No contact details'}</p>
                    </div>
                    {can(permission) && (
                      <button
                        type="button"
                        className="btn-secondary px-3 py-1.5 text-xs"
                        disabled={merging === `${kind}:${item.id}`}
                        onClick={() => merge(kind, item, others)}
                      >
                        {merging === `${kind}:${item.id}` ? <Spinner className="h-3.5 w-3.5" /> : <Layers size={14} />}
                        Keep this & merge {others.length}
                      </button>
                    )}
                  </div>
                )
              })}
            </div>
          ))}
        </div>
      ) : (
        <EmptyState compact icon={Layers} title={`No duplicate ${kind}`} description="Duplicate detection groups records with matching email or phone." />
      )}
    </SectionCard>
  )

  if (loading) return <LoadingBlock label="Loading duplicates…" />
  if (error) return <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>

  const leadGroups = groupDuplicates(leadRows)
  const contactGroups = groupDuplicates(contactRows)
  return (
    <>
      <PageHeader eyebrow="Relationships" title="Duplicates" description="Review duplicate leads and contacts and consolidate them safely." />
      <div className="space-y-5">
        {renderGroups('leads', leadGroups, (item) => item.name || item.email || item.phone || item.id, 'crm.lead.merge')}
        {renderGroups('contacts', contactGroups, (item) => `${item.first_name ?? ''} ${item.last_name ?? ''}`.trim() || item.email || item.phone || item.id, 'crm.contact.merge')}
      </div>
    </>
  )
}

export function ConsentLedgerPage() {
  const can = useAuth((state) => state.can)
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Consent ledger"
      description="Append-only consent capture, proof references and revocation history for every CRM subject."
      endpoint="/crm/consent-records"
      permission="crm.consent"
      searchPlaceholder="Search consent source…"
      emptyIcon={ShieldCheck}
      emptyTitle="No consent records yet"
      canCreate={false}
      canEdit={false}
      canDelete={false}
      fields={[]}
      filters={[
        { name: 'status', label: 'All statuses', options: ['opted_in', 'opted_out', 'revoked', 'unknown'] },
        { name: 'channel', label: 'All channels', options: ['whatsapp', 'email', 'sms', 'call'] },
      ]}
      columns={[
        { key: 'subject_type', label: 'Subject', render: (row) => <Primary title={row.subject_type} subtitle={String(row.subject_id ?? '').slice(0, 8)} /> },
        { key: 'channel', label: 'Channel', render: (row) => <TypeBadge value={row.channel} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'source', label: 'Source' },
        { key: 'proof_ref', label: 'Proof' },
        { key: 'captured_at', label: 'Captured', render: (row) => dateTimeLabel(row.captured_at) },
        { key: 'revoked_at', label: 'Revoked', render: (row) => (row.revoked_at ? dateTimeLabel(row.revoked_at) : '—') },
      ]}
      rowActions={[
        {
          label: 'Revoke consent',
          icon: Ban,
          tone: 'danger',
          show: (row) => can('crm.consent.revoke') && row.status === 'opted_in' && !row.revoked_at,
          onClick: async (row, { reload }) => {
            if (await postAction(`/crm/consent/${row.id}/revoke`, 'Consent revoked', 'A revocation record was appended to the ledger.')) reload()
          },
        },
      ]}
    />
  )
}

export function CrmOperationsPage() {
  const [health, setHealth] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    api.get('/crm/operations/health')
      .then((response) => {
        if (active) setHealth(response.data)
      })
      .catch((requestError) => {
        if (active) setError(apiErrorMessage(requestError, 'Unable to load CRM operations health.'))
      })
    return () => {
      active = false
    }
  }, [])

  const metrics = health ? [
    ['Unassigned leads', health.unassigned_leads],
    ['Overdue activities', health.overdue_activities],
    ['Support SLA breaches', health.support_sla_breaches],
    ['Failed campaign recipients', health.failed_campaign_recipients],
    ['CRM dead letters', health.crm_dead_letter_events],
    ['Payout failures', health.payout_failures],
  ] : []

  return (
    <>
      <PageHeader eyebrow="Revenue operations" title="CRM operations health" description="Tenant-scoped queues and failure signals requiring operational attention." />
      {error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : !health ? (
        <LoadingBlock label="Loading operational health…" />
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {metrics.map(([label, value]) => (
              <KpiCard key={label} label={label} value={num(value, 0)} icon={value > 0 ? ShieldCheck : CheckCircle2} tone={value > 0 ? 'rose' : 'gold'} />
            ))}
          </div>
          <SectionCard title="Active alerts" description={dateTimeLabel(health.generated_at)}>
            {!health.alerts?.length ? (
              <div className="p-5 text-sm font-semibold text-emerald-600">No active operational alerts.</div>
            ) : (
              <div className="space-y-2 p-5">
                {health.alerts.map((alert) => (
                  <div key={alert.code} className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-semibold text-rose-700">
                    {alert.code}: {alert.count}
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function AttributionPage() {
  const [model, setModel] = useState('linear')
  const [report, setReport] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    setError(null)
    api.get('/crm/attribution/report', { params: { model } })
      .then((response) => {
        if (active) setReport(response.data)
      })
      .catch((requestError) => {
        if (active) setError(apiErrorMessage(requestError, 'Unable to load attribution.'))
      })
    return () => {
      active = false
    }
  }, [model])

  const rows = report?.campaigns ?? []
  return (
    <>
      <PageHeader eyebrow="Revenue operations" title="Campaign attribution & ROI" description="Compare deterministic attribution models against recorded campaign spend and financial conversions." />
      <div className="mb-5 flex items-center gap-3">
        <label className="text-sm font-semibold text-muted" htmlFor="attribution-model">Attribution model</label>
        <select id="attribution-model" className="input max-w-[220px]" value={model} onChange={(event) => setModel(event.target.value)}>
          <option value="first_touch">First touch</option>
          <option value="last_touch">Last touch</option>
          <option value="linear">Linear</option>
          <option value="position_based">Position based</option>
          <option value="time_decay">Time decay</option>
        </select>
      </div>
      {error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : !report ? (
        <LoadingBlock label="Loading attribution…" />
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Campaign spend" value={num(report.total_spend ?? 0, 2)} icon={Wallet} />
            <KpiCard label="Attributed revenue" value={num(report.attributed_revenue ?? 0, 2)} icon={Handshake} tone="sky" />
            <KpiCard label="ROAS" value={report.roas == null ? '—' : num(report.roas, 2)} icon={BarChart3} tone="gold" />
            <KpiCard label="CAC" value={report.cac == null ? '—' : num(report.cac, 2)} icon={Target} tone="rose" />
          </div>
          <SectionCard title="Campaign performance" description={`${report.model_version} · ${report.traceable_touchpoints ?? 0} traceable touchpoints`}>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] border-collapse text-sm">
                <thead className="border-b border-line bg-surface-2/70">
                  <tr>
                    <th className="th">Campaign</th>
                    <th className="th text-right">Spend</th>
                    <th className="th text-right">Attributed revenue</th>
                    <th className="th text-right">ROAS</th>
                    <th className="th text-right">ROI</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.campaign} className="border-b border-line/70 last:border-0">
                      <td className="td"><Primary title={row.campaign} /></td>
                      <td className="td text-right"><Money value={row.spend} /></td>
                      <td className="td text-right"><Money value={row.attributed_revenue} /></td>
                      <td className="td text-right">{row.roas == null ? '—' : num(row.roas, 2)}</td>
                      <td className="td text-right">{row.roi == null ? '—' : pct(row.roi * 100)}</td>
                    </tr>
                  ))}
                  {!rows.length && (
                    <tr><td className="td py-8 text-center text-sm text-muted" colSpan={5}>No campaign spend or attribution data yet.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function CrmReportsPage() {
  const [reports, setReports] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    Promise.all([
      api.get('/crm/reports/pipeline'),
      api.get('/crm/reports/funnel'),
      api.get('/crm/reports/attribution'),
      api.get('/crm/reports/quotas'),
      api.get('/crm/reports/commissions'),
    ])
      .then(([pipeline, funnel, attribution, quotas, commissions]) => {
        if (!active) return
        setReports({
          pipeline: pipeline.data,
          funnel: funnel.data,
          attribution: attribution.data,
          quotas: quotas.data,
          commissions: commissions.data,
        })
      })
      .catch((requestError) => {
        if (active) setError(apiErrorMessage(requestError, 'Unable to load CRM reports.'))
      })
    return () => {
      active = false
    }
  }, [])

  const renderTable = (rows, columns) => (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] border-collapse text-sm">
        <thead className="border-b border-line bg-surface-2/70">
          <tr>
            {columns.map((column) => (
              <th key={column.key} className={`th ${column.align === 'right' ? 'text-right' : ''}`}>{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(rows ?? []).map((row, index) => (
            <tr key={row.id ?? row.quota_id ?? `${row.source ?? row.campaign ?? row.owner_id ?? 'row'}-${index}`} className="border-b border-line/70 last:border-0">
              {columns.map((column) => (
                <td key={column.key} className={`td ${column.align === 'right' ? 'text-right' : ''}`}>{column.render ? column.render(row) : row[column.key] ?? '—'}</td>
              ))}
            </tr>
          ))}
          {!rows?.length && (
            <tr><td className="td py-8 text-center text-sm text-muted" colSpan={columns.length}>No data yet.</td></tr>
          )}
        </tbody>
      </table>
    </div>
  )

  return (
    <>
      <PageHeader eyebrow="Relationships" title="CRM reports" description="Funnel, source attribution, quota attainment and commission health from live CRM data." />
      {error ? (
        <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div>
      ) : !reports ? (
        <LoadingBlock label="Loading CRM reports…" />
      ) : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Leads captured" value={reports.funnel.leads_total ?? 0} icon={Target} />
            <KpiCard label="Lead → deal" value={pct(reports.funnel.lead_to_deal_rate ?? 0)} icon={Handshake} tone="sky" />
            <KpiCard label="Deal win rate" value={pct(reports.funnel.deal_win_rate ?? 0)} icon={Award} tone="gold" />
            <KpiCard label="Avg sales cycle" value={`${num(reports.funnel.avg_sales_cycle_days ?? 0, 1)}d`} icon={Clock3} />
          </div>
          <SectionCard title="Funnel" description="Lead progression, deal outcomes and activity volume.">
            <div className="grid gap-3 p-5 sm:grid-cols-3 lg:grid-cols-5">
              {[
                ['Leads', reports.funnel.leads_total],
                ['Contacted', reports.funnel.leads_contacted],
                ['Qualified', reports.funnel.leads_qualified],
                ['Converted', reports.funnel.leads_converted],
                ['Lost leads', reports.funnel.leads_lost],
                ['Deals', reports.funnel.deals_total],
                ['Open', reports.funnel.deals_open],
                ['Won', reports.funnel.deals_won],
                ['Lost', reports.funnel.deals_lost],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl border border-line bg-surface-2/40 p-3">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-muted">{label}</p>
                  <p className="display mt-1 text-xl font-semibold text-ink">{num(value ?? 0)}</p>
                </div>
              ))}
            </div>
            <div className="grid gap-4 border-t border-line p-5 md:grid-cols-2">
              <div>
                <h3 className="mb-2 text-sm font-bold text-ink">Win / loss reasons</h3>
                <div className="space-y-2">
                  {(reports.funnel.win_loss_reasons ?? []).map((row, index) => (
                    <div key={`${row.reason}-${index}`} className="flex items-center justify-between text-xs">
                      <span className="text-ink-soft">{row.reason || 'Unspecified'}</span>
                      <span className="font-bold text-ink">{row.count}</span>
                    </div>
                  ))}
                  {!reports.funnel.win_loss_reasons?.length && <p className="text-xs text-muted">No closed-deal reasons recorded.</p>}
                </div>
              </div>
              <div>
                <h3 className="mb-2 text-sm font-bold text-ink">Activity volume</h3>
                <div className="space-y-2">
                  {(reports.funnel.activity_volume ?? []).map((row, index) => (
                    <div key={`${row.day ?? row.date ?? row.activity_type ?? index}`} className="flex items-center justify-between text-xs">
                      <span className="text-ink-soft">{row.day ?? row.date ?? row.activity_type ?? `Period ${index + 1}`}</span>
                      <span className="font-bold text-ink">{row.count ?? row.total ?? 0}</span>
                    </div>
                  ))}
                  {!reports.funnel.activity_volume?.length && <p className="text-xs text-muted">No activity volume yet.</p>}
                </div>
              </div>
            </div>
          </SectionCard>
          <SectionCard title="Source attribution" description="Lead conversion and won value by source and campaign.">
            <div className="space-y-4 p-5">
              {renderTable(reports.attribution.by_source, [
                { key: 'source', label: 'Source' },
                { key: 'leads', label: 'Leads', align: 'right' },
                { key: 'converted', label: 'Converted', align: 'right' },
                { key: 'won_deals', label: 'Won deals', align: 'right' },
                { key: 'won_amount', label: 'Won value', align: 'right', render: (row) => <Money value={row.won_amount} /> },
                { key: 'conversion_rate', label: 'Conversion', align: 'right', render: (row) => pct(row.conversion_rate ?? 0, 1) },
              ])}
              {renderTable(reports.attribution.by_campaign, [
                { key: 'campaign', label: 'Campaign' },
                { key: 'leads', label: 'Leads', align: 'right' },
                { key: 'converted', label: 'Converted', align: 'right' },
                { key: 'won_deals', label: 'Won deals', align: 'right' },
                { key: 'won_amount', label: 'Won value', align: 'right', render: (row) => <Money value={row.won_amount} /> },
                { key: 'conversion_rate', label: 'Conversion', align: 'right', render: (row) => pct(row.conversion_rate ?? 0, 1) },
              ])}
            </div>
          </SectionCard>
          <SectionCard title="Quota attainment" description="Targets versus closed-won performance by owner and territory.">
            {renderTable(reports.quotas.quotas, [
              { key: 'name', label: 'Quota' },
              { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
              { key: 'territory_id', label: 'Territory', render: (row) => <Ref lookup="territories" id={row.territory_id} /> },
              { key: 'period', label: 'Period', render: (row) => `${dateLabel(row.period_start)} – ${dateLabel(row.period_end)}` },
              { key: 'target_amount', label: 'Target', align: 'right', render: (row) => <Money value={row.target_amount} /> },
              { key: 'achieved_amount', label: 'Achieved', align: 'right', render: (row) => <Money value={row.achieved_amount} /> },
              { key: 'attainment_pct', label: 'Attainment', align: 'right', render: (row) => pct(row.attainment_pct ?? 0, 1) },
            ])}
          </SectionCard>
          <SectionCard title="Commission summary" description="Ledger totals by status and owner.">
            <div className="space-y-4 p-5">
              <div className="grid gap-3 sm:grid-cols-4">
                {[
                  ['Pending', reports.commissions.total_pending],
                  ['Approved', reports.commissions.total_approved],
                  ['Paid', reports.commissions.total_paid],
                  ['Reversed', reports.commissions.total_reversed],
                ].map(([label, value]) => (
                  <div key={label} className="rounded-xl border border-line p-3">
                    <p className="text-[10px] font-bold uppercase tracking-wider text-muted">{label}</p>
                    <p className="mt-1"><Money value={value} /></p>
                  </div>
                ))}
              </div>
              {renderTable(reports.commissions.by_owner, [
                { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
                { key: 'pending', label: 'Pending', align: 'right', render: (row) => <Money value={row.pending ?? 0} /> },
                { key: 'approved', label: 'Approved', align: 'right', render: (row) => <Money value={row.approved ?? 0} /> },
                { key: 'paid', label: 'Paid', align: 'right', render: (row) => <Money value={row.paid ?? 0} /> },
                { key: 'reversed', label: 'Reversed', align: 'right', render: (row) => <Money value={row.reversed ?? 0} /> },
              ])}
            </div>
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function LifecycleStagesPage() {
  return (
    <ResourcePage
      eyebrow="Customer success"
      title="Lifecycle stages"
      description="Tenant-configurable onboarding, active, growth, renewal, at-risk, dormant and churn stages."
      endpoint="/crm/lifecycle-stages"
      permission="crm.lifecycle"
      createLabel="New lifecycle stage"
      searchPlaceholder="Search lifecycle stages…"
      emptyIcon={Workflow}
      emptyTitle="No lifecycle stages configured"
      columns={[
        { key: 'name', label: 'Stage', render: (row) => <Primary title={row.name} subtitle={row.code} /> },
        { key: 'sequence', label: 'Sequence', align: 'right' },
        { key: 'category', label: 'Category' },
        { key: 'is_terminal', label: 'Terminal', render: (row) => <Status value={row.is_terminal ? 'yes' : 'no'} /> },
        { key: 'is_active', label: 'Status', render: (row) => <Status value={row.is_active ? 'active' : 'inactive'} /> },
      ]}
      fields={[
        { name: 'name', label: 'Stage name', required: true },
        { name: 'code', label: 'Stage code', required: true },
        { name: 'category', label: 'Category', required: true, default: 'active' },
        { name: 'sequence', label: 'Sequence', type: 'number', default: 10 },
        { name: 'is_terminal', label: 'Terminal stage', type: 'boolean', default: false },
        { name: 'description', label: 'Description', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function ForecastPage() {
  const today = new Date()
  const periodStart = new Date(today.getFullYear(), today.getMonth(), 1).toISOString().slice(0, 10)
  const periodEnd = new Date(today.getFullYear(), today.getMonth() + 1, 0).toISOString().slice(0, 10)
  const [report, setReport] = useState(null)
  const [accuracy, setAccuracy] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    Promise.all([
      api.get('/crm/forecast', { params: { period_start: periodStart, period_end: periodEnd } }),
      api.get('/crm/forecast/accuracy', { params: { period_start: periodStart, period_end: periodEnd } }),
    ])
      .then(([forecastResponse, accuracyResponse]) => {
        if (!active) return
        setReport(forecastResponse.data)
        setAccuracy(accuracyResponse.data)
      })
      .catch((requestError) => {
        if (active) setError(apiErrorMessage(requestError, 'Unable to load forecast.'))
      })
    return () => {
      active = false
    }
  }, [])

  return (
    <>
      <PageHeader eyebrow="Revenue operations" title="Sales forecast" description="Explainable weighted pipeline, commit forecast and Finance-backed actual accuracy." />
      {error ? <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div> : !report ? <LoadingBlock label="Loading forecast…" /> : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Weighted pipeline" value={num(report.weighted_pipeline ?? 0, 2)} icon={Target} />
            <KpiCard label="Commit" value={num(report.commit_forecast ?? 0, 2)} icon={Handshake} tone="sky" />
            <KpiCard label="Closed actual" value={num(report.closed_actual ?? 0, 2)} icon={Wallet} tone="gold" />
            <KpiCard label="Forecast accuracy" value={accuracy?.accuracy_pct == null ? '—' : pct(accuracy.accuracy_pct)} icon={BarChart3} tone="rose" />
          </div>
          <SectionCard title="Forecast categories" description="CRM estimates are separate from posted Finance/Sales actual revenue.">
            <div className="grid gap-3 p-5 sm:grid-cols-3">
              {['pipeline', 'best_case', 'commit', 'closed'].map((category) => (
                <div key={category} className="rounded-xl border border-line p-4">
                  <div className="text-xs font-semibold uppercase text-muted">{category.replace('_', ' ')}</div>
                  <div className="mt-2 text-xl font-bold"><Money value={report[category] ?? 0} /></div>
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function QualificationPage() {
  const [dataset, setDataset] = useState(null)
  const [models, setModels] = useState([])
  const [recommendations, setRecommendations] = useState([])
  const [error, setError] = useState(null)

  const refresh = async () => {
    setError(null)
    try {
      const [datasetResponse, modelsResponse, recommendationsResponse] = await Promise.all([
        api.get('/crm/qualification/dataset'),
        api.get('/crm/qualification/models'),
        api.get('/crm/qualification/recommendations'),
      ])
      setDataset(datasetResponse.data)
      setModels(modelsResponse.data)
      setRecommendations(recommendationsResponse.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load qualification governance.'))
    }
  }

  useEffect(() => {
    refresh()
  }, [])

  return (
    <>
      <PageHeader eyebrow="AI operations" title="Lead qualification" description="Explain deterministic scoring, predictive model governance and human recommendation reviews." />
      {error ? <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div> : !dataset ? <LoadingBlock label="Loading qualification…" /> : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Labelled leads" value={dataset.data_quality?.labelled_samples ?? 0} icon={Target} />
            <KpiCard label="Data sufficient" value={dataset.data_quality?.sufficient ? 'Yes' : 'No'} icon={ShieldCheck} tone="gold" />
            <KpiCard label="Models" value={models.length} icon={Sparkles} tone="sky" />
            <KpiCard label="Review queue" value={recommendations.filter((item) => item.status === 'proposed').length} icon={ListChecks} tone="rose" />
          </div>
          <SectionCard title="Model and recommendation governance" description="Only approved models may replace the deterministic rule-v1 fallback.">
            <div className="grid gap-3 p-5 sm:grid-cols-2">
              {models.map((model) => (
                <div key={model.id} className="rounded-xl border border-line p-4">
                  <Primary title={model.name} subtitle={model.version} />
                  <div className="mt-3"><Status value={model.status} /></div>
                </div>
              ))}
              {!models.length && <div className="text-sm text-muted">No predictive models have been trained.</div>}
            </div>
          </SectionCard>
        </div>
      )}
    </>
  )
}

export function RoutingPoolsPage() {
  const [pools, setPools] = useState([])
  const [workload, setWorkload] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({
    name: '',
    code: '',
    strategy: 'round_robin',
    priority: 0,
    sla_minutes: 60,
    first_response_minutes: 30,
    unassigned_escalation_minutes: 30,
    criteria: '{}',
  })

  const refresh = async () => {
    setLoading(true)
    setError(null)
    try {
      const [poolsResponse, workloadResponse] = await Promise.all([
        api.get('/crm/routing/pools'),
        api.get('/crm/routing/workload'),
      ])
      setPools(poolsResponse.data)
      setWorkload(workloadResponse.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Unable to load routing configuration.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refresh()
  }, [])

  const createPool = async (event) => {
    event.preventDefault()
    try {
      await api.post('/crm/routing/pools', {
        ...form,
        priority: Number(form.priority),
        sla_minutes: Number(form.sla_minutes),
        first_response_minutes: Number(form.first_response_minutes),
        unassigned_escalation_minutes: Number(form.unassigned_escalation_minutes),
        criteria: JSON.parse(form.criteria || '{}'),
      })
      toast.success('Routing pool created', 'The pool is ready for members and matching.')
      setCreating(false)
      setForm({ name: '', code: '', strategy: 'round_robin', priority: 0, sla_minutes: 60, first_response_minutes: 30, unassigned_escalation_minutes: 30, criteria: '{}' })
      await refresh()
    } catch (requestError) {
      toast.error('Could not create routing pool', apiErrorMessage(requestError))
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Lead operations"
        title="Routing pools"
        description="Configure deterministic round-robin or least-loaded lead assignment, capacity and escalation."
        actions={<button className="btn-primary" onClick={() => setCreating(true)}>New routing pool</button>}
      />
      {error ? <div className="card p-6 text-sm font-semibold text-rose-600">{error}</div> : loading ? <LoadingBlock label="Loading routing pools…" /> : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-3">
            <KpiCard label="Pool members" value={workload?.members?.length ?? 0} icon={MapIcon} />
            <KpiCard label="Unassigned leads" value={workload?.unassigned_count ?? 0} icon={Target} tone="gold" />
            <KpiCard label="Overdue first response" value={workload?.first_response_overdue_count ?? 0} icon={Clock3} tone="rose" />
          </div>
          <SectionCard title="Active pools" description="Pool priority is evaluated from highest priority to lowest.">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] border-collapse text-sm">
                <thead className="border-b border-line bg-surface-2/70">
                  <tr><th className="th">Pool</th><th className="th">Strategy</th><th className="th text-right">Cursor</th><th className="th text-right">Priority</th><th className="th text-right">Escalation</th><th className="th">Status</th></tr>
                </thead>
                <tbody>
                  {pools.map((pool) => (
                    <tr key={pool.id} className="border-b border-line/70 last:border-0">
                      <td className="td"><Primary title={pool.name} subtitle={pool.code} /></td>
                      <td className="td"><Status value={pool.strategy} /></td>
                      <td className="td text-right">{pool.cursor}</td>
                      <td className="td text-right">{pool.priority}</td>
                      <td className="td text-right">{pool.unassigned_escalation_minutes}m</td>
                      <td className="td"><Status value={pool.is_active ? 'active' : 'inactive'} /></td>
                    </tr>
                  ))}
                  {!pools.length && <tr><td className="td py-8 text-center text-muted" colSpan={6}>No routing pools configured.</td></tr>}
                </tbody>
              </table>
            </div>
          </SectionCard>
        </div>
      )}
      {creating && (
        <Modal open={creating} title="New routing pool" onClose={() => setCreating(false)}>
          <form className="grid gap-4 sm:grid-cols-2" onSubmit={createPool}>
            <label className="field">Pool name<input className="input" required value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></label>
            <label className="field">Code<input className="input" required value={form.code} onChange={(event) => setForm({ ...form, code: event.target.value })} /></label>
            <label className="field">Strategy<select className="input" value={form.strategy} onChange={(event) => setForm({ ...form, strategy: event.target.value })}><option value="round_robin">Round robin</option><option value="least_loaded">Least loaded</option><option value="manual">Manual</option></select></label>
            <label className="field">Priority<input className="input" type="number" value={form.priority} onChange={(event) => setForm({ ...form, priority: event.target.value })} /></label>
            <label className="field">SLA minutes<input className="input" type="number" value={form.sla_minutes} onChange={(event) => setForm({ ...form, sla_minutes: event.target.value })} /></label>
            <label className="field">First response minutes<input className="input" type="number" value={form.first_response_minutes} onChange={(event) => setForm({ ...form, first_response_minutes: event.target.value })} /></label>
            <label className="field sm:col-span-2">Matching criteria JSON<textarea className="input min-h-24" value={form.criteria} onChange={(event) => setForm({ ...form, criteria: event.target.value })} /></label>
            <div className="sm:col-span-2 flex justify-end gap-2"><button type="button" className="btn-secondary" onClick={() => setCreating(false)}>Cancel</button><button type="submit" className="btn-primary">Create pool</button></div>
          </form>
        </Modal>
      )}
    </>
  )
}

export function TerritoriesPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Territories"
      description="Sales territories with matching criteria, hierarchy and default ownership."
      endpoint="/crm/territories"
      permission="crm.territory"
      createLabel="New territory"
      searchPlaceholder="Search territories…"
      emptyIcon={MapIcon}
      emptyTitle="No territories configured"
      columns={[
        { key: 'name', label: 'Territory', render: (row) => <Primary title={row.name} subtitle={row.code} /> },
        { key: 'parent_id', label: 'Parent', render: (row) => <Ref lookup="territories" id={row.parent_id} /> },
        { key: 'owner_id', label: 'Default owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
        { key: 'priority', label: 'Priority', align: 'right' },
        { key: 'is_active', label: 'Status', render: (row) => <Status value={row.is_active ? 'active' : 'inactive'} /> },
      ]}
      fields={[
        { name: 'name', label: 'Territory name', required: true },
        { name: 'code', label: 'Code', required: true },
        { name: 'parent_id', label: 'Parent territory', type: 'reference', lookup: 'territories' },
        { name: 'owner_id', label: 'Default owner', type: 'reference', lookup: 'users' },
        { name: 'priority', label: 'Priority', type: 'number', default: 0 },
        { name: 'description', label: 'Description', type: 'textarea', colSpan: 2 },
        { name: 'criteria', label: 'Matching criteria (JSON)', type: 'json', default: '{}', colSpan: 2, help: 'Example: {"state": "Karnataka", "source": "whatsapp"}' },
      ]}
    />
  )
}

export function QuotasPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Quotas"
      description="Revenue and deal-count targets by territory, owner and period."
      endpoint="/crm/quotas"
      permission="crm.quota"
      createLabel="New quota"
      searchPlaceholder="Search quotas…"
      emptyIcon={Target}
      emptyTitle="No quotas configured"
      columns={[
        { key: 'name', label: 'Quota', render: (row) => <Primary title={row.name} subtitle={`${dateLabel(row.period_start)} – ${dateLabel(row.period_end)}`} /> },
        { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
        { key: 'territory_id', label: 'Territory', render: (row) => <Ref lookup="territories" id={row.territory_id} /> },
        { key: 'target_amount', label: 'Target amount', align: 'right', render: (row) => <Money value={row.target_amount} /> },
        { key: 'target_count', label: 'Target deals', align: 'right' },
      ]}
      fields={[
        { name: 'name', label: 'Quota name', required: true, colSpan: 2 },
        { name: 'territory_id', label: 'Territory', type: 'reference', lookup: 'territories' },
        { name: 'owner_id', label: 'Owner', type: 'reference', lookup: 'users' },
        { name: 'period_start', label: 'Period start', type: 'date', required: true },
        { name: 'period_end', label: 'Period end', type: 'date', required: true },
        { name: 'target_amount', label: 'Target amount', type: 'number', default: 0 },
        { name: 'target_count', label: 'Target deal count', type: 'number', default: 0 },
        { name: 'currency', label: 'Currency', default: 'INR' },
        { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function CommissionRulesPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Commission rules"
      description="Eligibility thresholds and payout rates applied when deals are won."
      endpoint="/crm/commission-rules"
      permission="crm.commissionrule"
      createLabel="New commission rule"
      searchPlaceholder="Search commission rules…"
      emptyIcon={Wallet}
      emptyTitle="No commission rules configured"
      columns={[
        { key: 'name', label: 'Rule', render: (row) => <Primary title={row.name} subtitle={`Min ${row.min_amount ?? 0}`} /> },
        { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
        { key: 'territory_id', label: 'Territory', render: (row) => <Ref lookup="territories" id={row.territory_id} /> },
        { key: 'rate_pct', label: 'Rate', align: 'right', render: (row) => pct(row.rate_pct ?? 0, 2) },
        { key: 'flat_amount', label: 'Flat amount', align: 'right', render: (row) => <Money value={row.flat_amount} /> },
        { key: 'effective_from', label: 'Effective', render: (row) => (row.effective_from ? `${dateLabel(row.effective_from)} – ${row.effective_to ? dateLabel(row.effective_to) : 'open'}` : '—') },
      ]}
      fields={[
        { name: 'name', label: 'Rule name', required: true, colSpan: 2 },
        { name: 'territory_id', label: 'Territory', type: 'reference', lookup: 'territories' },
        { name: 'owner_id', label: 'Owner', type: 'reference', lookup: 'users' },
        { name: 'rate_pct', label: 'Rate %', type: 'number', default: 0 },
        { name: 'flat_amount', label: 'Flat amount', type: 'number', default: 0 },
        { name: 'min_amount', label: 'Minimum deal amount', type: 'number', default: 0 },
        { name: 'effective_from', label: 'Effective from', type: 'date' },
        { name: 'effective_to', label: 'Effective to', type: 'date' },
        { name: 'notes', label: 'Notes', type: 'textarea', colSpan: 2 },
      ]}
    />
  )
}

export function CommissionsPage() {
  const can = useAuth((state) => state.can)
  const changeStatus = async (row, status, reload) => {
    const payload = status === 'reversed' ? { status, reason: 'Reversed from commission ledger' } : { status }
    if (await postAction(`/crm/commissions/${row.id}/status`, 'Commission updated', `Commission marked ${status}.`, payload)) reload()
  }
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Commissions"
      description="Commission ledger generated from won deals with approval, payment and reversal controls."
      endpoint="/crm/commissions"
      permission="crm.commission"
      searchPlaceholder="Search idempotency key…"
      emptyIcon={Wallet}
      emptyTitle="No commissions yet"
      canCreate={false}
      canEdit={false}
      canDelete={false}
      fields={[]}
      filters={[
        { name: 'status', label: 'All statuses', options: ['pending', 'approved', 'paid', 'reversed'] },
        { name: 'owner_id', label: 'Owner', options: [] },
      ]}
      columns={[
        { key: 'deal_id', label: 'Deal', render: (row) => <Ref lookup="deals" id={row.deal_id} /> },
        { key: 'owner_id', label: 'Owner', render: (row) => <Ref lookup="users" id={row.owner_id} /> },
        { key: 'basis_amount', label: 'Basis', align: 'right', render: (row) => <Money value={row.basis_amount} /> },
        { key: 'rate_pct', label: 'Rate', align: 'right', render: (row) => pct(row.rate_pct ?? 0, 2) },
        { key: 'commission_amount', label: 'Commission', align: 'right', render: (row) => <Money value={row.commission_amount} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'approved_at', label: 'Approved', render: (row) => (row.approved_at ? dateLabel(row.approved_at) : '—') },
      ]}
      rowActions={[
        {
          label: 'Approve commission',
          icon: CheckCircle2,
          tone: 'positive',
          show: (row) => can('crm.commission.approve') && row.status === 'pending',
          onClick: (row, { reload }) => changeStatus(row, 'approved', reload),
        },
        {
          label: 'Mark paid',
          icon: Award,
          show: (row) => can('crm.commission.approve') && row.status === 'approved',
          onClick: (row, { reload }) => changeStatus(row, 'paid', reload),
        },
        {
          label: 'Reverse commission',
          icon: Ban,
          tone: 'danger',
          show: (row) => can('crm.commission.approve') && ['pending', 'approved', 'paid'].includes(row.status),
          onClick: (row, { reload }) => changeStatus(row, 'reversed', reload),
        },
      ]}
    />
  )
}

export function JourneysPage() {
  const can = useAuth((state) => state.can)
  const [running, setRunning] = useState(false)
  const runJourneys = async () => {
    setRunning(true)
    try {
      const { data } = await api.post('/crm/journeys/process', {})
      toast.success('Journeys processed', `${data.processed ?? 0} active enrollment(s) processed.`)
    } catch (error) {
      toast.error('Could not process journeys', apiErrorMessage(error))
    } finally {
      setRunning(false)
    }
  }
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Customer journeys"
      description="Event-triggered journeys that create activities or tracked emails without silent stage changes."
      endpoint="/crm/journeys"
      permission="crm.journey"
      createLabel="New journey"
      searchPlaceholder="Search journeys…"
      emptyIcon={Workflow}
      emptyTitle="No journeys configured"
      headerActions={
        can('crm.journey.run') ? (
          <button type="button" className="btn-secondary" onClick={runJourneys} disabled={running}>
            {running ? <Spinner className="h-4 w-4" /> : <Workflow size={15} />}
            Process due enrollments
          </button>
        ) : null
      }
      columns={[
        { key: 'name', label: 'Journey', render: (row) => <Primary title={row.name} subtitle={row.description || 'No description'} /> },
        { key: 'trigger_event', label: 'Trigger', render: (row) => <TypeBadge value={row.trigger_event} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'steps', label: 'Steps', align: 'right', render: (row) => row.steps?.length ?? 0 },
        { key: 'reentry', label: 'Re-entry', render: (row) => <Status value={row.reentry ? 'active' : 'inactive'} /> },
        { key: 'created_at', label: 'Created', render: (row) => dateLabel(row.created_at) },
      ]}
      fields={[
        { name: 'name', label: 'Journey name', required: true, colSpan: 2 },
        { name: 'trigger_event', label: 'Trigger event', type: 'select', required: true, default: 'lead.created', options: ['lead.created', 'lead.qualified', 'deal.won', 'engagement.received'] },
        { name: 'status', label: 'Status', type: 'select', default: 'draft', options: ['draft', 'active', 'paused'] },
        { name: 'description', label: 'Description', type: 'textarea', colSpan: 2 },
        { name: 'conditions', label: 'Conditions (JSON)', type: 'json', default: '{}', colSpan: 2, help: 'Example: {"source": "whatsapp"}' },
        { name: 'steps', label: 'Steps (JSON array)', type: 'json', default: '[]', colSpan: 2, help: 'Example: [{"action": "create_activity", "activity_type": "task", "subject": "Follow up"}]' },
        { name: 'reentry', label: 'Allow re-entry', type: 'checkbox' },
      ]}
    />
  )
}

export function JourneyEnrollmentsPage() {
  return (
    <ResourcePage
      eyebrow="Relationships"
      title="Journey enrollments"
      description="Active and completed journey runs across leads, contacts and deals."
      endpoint="/crm/journey-enrollments"
      permission="crm.journeyenrollment"
      searchPlaceholder="Search enrollments…"
      emptyIcon={Workflow}
      emptyTitle="No journey enrollments yet"
      canCreate={false}
      canEdit={false}
      canDelete={false}
      fields={[]}
      filters={[{ name: 'status', label: 'All statuses', options: ['active', 'completed', 'failed', 'cancelled'] }]}
      columns={[
        { key: 'journey_id', label: 'Journey', render: (row) => <Ref lookup="journeys" id={row.journey_id} /> },
        { key: 'lead_id', label: 'Lead', render: (row) => <Ref lookup="leads" id={row.lead_id} /> },
        { key: 'status', label: 'Status', render: (row) => <Status value={row.status} /> },
        { key: 'current_step', label: 'Step', align: 'right' },
        { key: 'enrolled_at', label: 'Enrolled', render: (row) => dateTimeLabel(row.enrolled_at) },
        { key: 'completed_at', label: 'Completed', render: (row) => (row.completed_at ? dateTimeLabel(row.completed_at) : '—') },
      ]}
    />
  )
}

export function EmailEventsPage() {
  const can = useAuth((state) => state.can)
  const [refreshKey, setRefreshKey] = useState(0)
  const [open, setOpen] = useState(false)
  const [sending, setSending] = useState(false)
  const [form, setForm] = useState({ subject: '', body: '', to: '', lead_id: null, contact_id: null, deal_id: null, link_url: '' })

  const update = (name, value) => setForm((current) => ({ ...current, [name]: value }))

  const send = async () => {
    if (!form.subject.trim() || !form.body.trim()) return
    setSending(true)
    try {
      const payload = { subject: form.subject.trim(), body: form.body.trim() }
      for (const key of ['to', 'link_url']) if (form[key]) payload[key] = form[key]
      for (const key of ['lead_id', 'contact_id', 'deal_id']) if (form[key]) payload[key] = form[key]
      const { data } = await api.post('/crm/engagements/email', payload)
      toast.success('Tracked email queued', `Open pixel and unsubscribe links generated (${String(data.tracking_id).slice(0, 8)}…).`)
      setOpen(false)
      setForm({ subject: '', body: '', to: '', lead_id: null, contact_id: null, deal_id: null, link_url: '' })
      setRefreshKey((key) => key + 1)
    } catch (error) {
      toast.error('Could not send email', apiErrorMessage(error))
    } finally {
      setSending(false)
    }
  }

  return (
    <>
      <ResourcePage
        key={refreshKey}
        eyebrow="Relationships"
        title="Email events"
        description="Tracked email delivery, opens, clicks and unsubscribes captured back onto CRM records."
        endpoint="/crm/email-events"
        permission="crm.email"
        searchPlaceholder="Search tracking ID…"
        emptyIcon={Mail}
        emptyTitle="No email events yet"
        canCreate={false}
        canEdit={false}
        canDelete={false}
        fields={[]}
        filters={[{ name: 'event_type', label: 'All events', options: ['sent', 'delivered', 'opened', 'clicked', 'unsubscribed'] }]}
        headerActions={
          can('crm.email.send') ? (
            <button type="button" className="btn-primary" onClick={() => setOpen(true)}>
              <Send size={15} /> Send tracked email
            </button>
          ) : null
        }
        columns={[
          { key: 'tracking_id', label: 'Tracking ID', render: (row) => <span className="font-mono text-xs">{String(row.tracking_id).slice(0, 12)}…</span> },
          { key: 'event_type', label: 'Event', render: (row) => <TypeBadge value={row.event_type} /> },
          { key: 'lead_id', label: 'Lead', render: (row) => <Ref lookup="leads" id={row.lead_id} /> },
          { key: 'contact_id', label: 'Contact', render: (row) => <Ref lookup="contacts" id={row.contact_id} /> },
          { key: 'deal_id', label: 'Deal', render: (row) => <Ref lookup="deals" id={row.deal_id} /> },
          { key: 'url', label: 'URL', render: (row) => row.url || '—' },
          { key: 'occurred_at', label: 'Occurred', render: (row) => dateTimeLabel(row.occurred_at) },
        ]}
      />
      <Modal
        open={open}
        onClose={() => !sending && setOpen(false)}
        title="Send tracked email"
        description="Creates an outbound engagement and tracking links for opens, clicks and unsubscribe."
        size="md"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setOpen(false)} disabled={sending}>Cancel</button>
            <button type="button" className="btn-primary" onClick={send} disabled={sending || !form.subject.trim() || !form.body.trim()}>
              {sending && <Spinner className="h-4 w-4" />}
              Send email
            </button>
          </>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <label className="label" htmlFor="email-subject">Subject *</label>
            <input id="email-subject" className="input" value={form.subject} onChange={(event) => update('subject', event.target.value)} />
          </div>
          <div>
            <label className="label">Lead</label>
            <RemoteSelect lookup="leads" value={form.lead_id} onChange={(value) => update('lead_id', value)} />
          </div>
          <div>
            <label className="label">Contact</label>
            <RemoteSelect lookup="contacts" value={form.contact_id} onChange={(value) => update('contact_id', value)} />
          </div>
          <div>
            <label className="label">Deal</label>
            <RemoteSelect lookup="deals" value={form.deal_id} onChange={(value) => update('deal_id', value)} />
          </div>
          <div>
            <label className="label" htmlFor="email-to">Override recipient</label>
            <input id="email-to" className="input" value={form.to} onChange={(event) => update('to', event.target.value)} placeholder="Optional email address" />
          </div>
          <div className="sm:col-span-2">
            <label className="label" htmlFor="email-link">Tracked link URL</label>
            <input id="email-link" className="input" value={form.link_url} onChange={(event) => update('link_url', event.target.value)} placeholder="https://…" />
          </div>
          <div className="sm:col-span-2">
            <label className="label" htmlFor="email-body">Body *</label>
            <textarea id="email-body" className="input min-h-[110px] resize-y" value={form.body} onChange={(event) => update('body', event.target.value)} />
          </div>
        </div>
      </Modal>
    </>
  )
}
