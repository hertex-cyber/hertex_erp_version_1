import { useCallback, useEffect, useMemo, useState } from 'react'
import { Plus, RefreshCw, Trash2 } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const OUTCOMES = ['qualified', 'interested', 'callback_requested', 'not_interested', 'no_answer', 'wrong_number', 'opted_out', 'needs_human', 'unknown']
const FOLLOW_UP_STATUSES = ['open', 'in_progress', 'completed', 'cancelled', 'escalated']
const PRIORITIES = ['low', 'normal', 'high', 'urgent']

const emptyPolicy = {
  name: '',
  outcome: 'qualified',
  enabled: true,
  min_confidence: 0.8,
  min_qualification_score: 60,
  target_lead_status: '',
  add_score_evidence: true,
  description: '',
  priority: 0,
  auto_assign: true,
  respect_existing_owner: true,
  create_follow_up: true,
  follow_up_sla_minutes: 240,
  callback_sla_minutes: 60,
  escalation_minutes: 120,
}

function healthTone(status) {
  if (status === 'healthy') return 'positive'
  if (status === 'degraded') return 'warning'
  if (status === 'misconfigured') return 'danger'
  return 'neutral'
}

export default function IntegrationPage() {
  const [settings, setSettings] = useState({ enabled: false, auto_dial_enabled: false, agent_id: null })
  const [health, setHealth] = useState(null)
  const [agents, setAgents] = useState([])
  const [policies, setPolicies] = useState([])
  const [followUps, setFollowUps] = useState([])
  const [actions, setActions] = useState([])
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [policyOpen, setPolicyOpen] = useState(false)
  const [editingPolicyId, setEditingPolicyId] = useState(null)
  const [policyForm, setPolicyForm] = useState(emptyPolicy)
  const [policyError, setPolicyError] = useState('')
  const [followUpError, setFollowUpError] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const [settingsResponse, healthResponse, agentResponse, policyResponse, followUpResponse, actionResponse, statusResponse] = await Promise.all([
        api.get('/ai-calling/integrations/crm'),
        api.get('/ai-calling/integrations/crm/health'),
        api.get('/ai-calling/agents'),
        api.get('/ai-calling/integrations/crm/policies'),
        api.get('/ai-calling/integrations/crm/follow-ups', { params: { limit: 200 } }),
        api.get('/ai-calling/integrations/crm/actions', { params: { limit: 100 } }),
        api.get('/ai-calling/status'),
      ])
      setSettings(settingsResponse.data)
      setHealth(healthResponse.data)
      setAgents(agentResponse.data)
      setPolicies(policyResponse.data)
      setFollowUps(followUpResponse.data)
      setActions(actionResponse.data)
      setStatus(statusResponse.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const publishedAgents = useMemo(() => agents.filter((agent) => agent.published_version_number), [agents])
  const openFollowUps = useMemo(() => followUps.filter((item) => ['open', 'in_progress', 'escalated'].includes(item.status)), [followUps])
  const closedFollowUps = useMemo(() => followUps.filter((item) => !['open', 'in_progress', 'escalated'].includes(item.status)), [followUps])

  const saveSettings = async (event) => {
    event.preventDefault()
    setBusyKey('settings')
    setError('')
    setNotice('')
    try {
      const payload = {
        enabled: Boolean(settings.enabled),
        auto_dial_enabled: Boolean(settings.auto_dial_enabled),
        agent_id: settings.agent_id || null,
      }
      const response = await api.put('/ai-calling/integrations/crm', payload)
      setSettings(response.data)
      setNotice('CRM integration settings saved.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const processEvents = async () => {
    setBusyKey('process')
    setNotice('')
    setError('')
    try {
      const response = await api.post('/ai-calling/integrations/crm/process', {})
      setNotice(`Processed CRM events: inbox ${JSON.stringify(response.data.inbox)}, outbox ${JSON.stringify(response.data.outbox)}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const replayDeadLetters = async () => {
    setBusyKey('replay')
    setNotice('')
    setError('')
    try {
      const response = await api.post('/ai-calling/integrations/crm/events/retry', {})
      setNotice(`Dead-letter replay: ${response.data.inbox_replayed} inbox, ${response.data.outbox_replayed} outbox.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const openCreatePolicy = () => {
    setEditingPolicyId(null)
    setPolicyForm(emptyPolicy)
    setPolicyError('')
    setPolicyOpen(true)
  }

  const openEditPolicy = (policy) => {
    setEditingPolicyId(policy.id)
    setPolicyForm({
      name: policy.name,
      outcome: policy.outcome,
      enabled: policy.enabled,
      min_confidence: policy.min_confidence,
      min_qualification_score: policy.min_qualification_score,
      target_lead_status: policy.target_lead_status || '',
      add_score_evidence: policy.add_score_evidence,
      description: policy.description || '',
      priority: policy.priority,
      auto_assign: policy.auto_assign,
      respect_existing_owner: policy.respect_existing_owner,
      create_follow_up: policy.create_follow_up,
      follow_up_sla_minutes: policy.follow_up_sla_minutes,
      callback_sla_minutes: policy.callback_sla_minutes,
      escalation_minutes: policy.escalation_minutes,
    })
    setPolicyError('')
    setPolicyOpen(true)
  }

  const policyPayload = () => ({
    name: policyForm.name.trim(),
    outcome: policyForm.outcome,
    enabled: Boolean(policyForm.enabled),
    min_confidence: Number(policyForm.min_confidence),
    min_qualification_score: Number(policyForm.min_qualification_score),
    target_lead_status: policyForm.target_lead_status.trim() || null,
    add_score_evidence: Boolean(policyForm.add_score_evidence),
    description: policyForm.description.trim() || null,
    priority: Number(policyForm.priority),
    auto_assign: Boolean(policyForm.auto_assign),
    respect_existing_owner: Boolean(policyForm.respect_existing_owner),
    create_follow_up: Boolean(policyForm.create_follow_up),
    follow_up_sla_minutes: Number(policyForm.follow_up_sla_minutes),
    callback_sla_minutes: Number(policyForm.callback_sla_minutes),
    escalation_minutes: Number(policyForm.escalation_minutes),
  })

  const savePolicy = async (event) => {
    event.preventDefault()
    setPolicyError('')
    setBusyKey('policy')
    try {
      const payload = policyPayload()
      if (editingPolicyId) await api.patch(`/ai-calling/integrations/crm/policies/${editingPolicyId}`, payload)
      else await api.post('/ai-calling/integrations/crm/policies', payload)
      setPolicyOpen(false)
      setNotice(editingPolicyId ? 'Automation policy updated.' : 'Automation policy created.')
      await refresh()
    } catch (requestError) {
      setPolicyError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const deletePolicy = async (policy) => {
    if (!window.confirm(`Delete automation policy "${policy.name}" for outcome ${policy.outcome}?`)) return
    setBusyKey(`policy-${policy.id}`)
    setNotice('')
    setError('')
    try {
      await api.delete(`/ai-calling/integrations/crm/policies/${policy.id}`)
      setNotice('Automation policy deleted.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const updateFollowUp = async (item, patch) => {
    setBusyKey(`followup-${item.id}`)
    setFollowUpError('')
    setNotice('')
    try {
      await api.patch(`/ai-calling/integrations/crm/follow-ups/${item.id}`, patch)
      setNotice('CRM follow-up updated.')
      await refresh()
    } catch (requestError) {
      setFollowUpError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="CRM integration"
        description="Configure optional CRM auto-dial, integration health, approved assessment automation policies, and follow-up tasks."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      {loading && <p className="mb-4 text-sm text-muted">Loading CRM integration…</p>}
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-5 xl:grid-cols-3">
        <SectionCard title="Integration settings" description="AI Calling recommends outcomes; CRM policies decide whether and how to apply them." bodyClassName="space-y-3 p-5">
          <form className="space-y-3" onSubmit={saveSettings}>
            <label className="flex items-start gap-2 text-xs text-ink-soft">
              <input type="checkbox" className="mt-0.5" checked={Boolean(settings.enabled)} onChange={(event) => setSettings((current) => ({ ...current, enabled: event.target.checked }))} />
              <span><span className="font-semibold text-ink">Enable CRM connector</span><br />Allow CRM lead events and call projection synchronization for this workspace.</span>
            </label>
            <label className="flex items-start gap-2 text-xs text-ink-soft">
              <input type="checkbox" className="mt-0.5" checked={Boolean(settings.auto_dial_enabled)} onChange={(event) => setSettings((current) => ({ ...current, auto_dial_enabled: event.target.checked }))} />
              <span><span className="font-semibold text-ink">Automatic CRM auto-dial</span><br />Queue eligible lead calls using the published agent below.</span>
            </label>
            <label className="block text-xs font-semibold text-ink-soft">
              Auto-dial agent
              <select className="input mt-1" value={settings.agent_id || ''} onChange={(event) => setSettings((current) => ({ ...current, agent_id: event.target.value || null }))}>
                <option value="">No auto-dial agent</option>
                {publishedAgents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name} · published v{agent.published_version_number}</option>)}
              </select>
              {agents.length > publishedAgents.length && <span className="mt-1 block text-[11px] font-normal text-amber-700">Only agents with a published version can be selected.</span>}
            </label>
            <button type="submit" className="btn-primary" disabled={busyKey === 'settings'}>{busyKey === 'settings' ? 'Saving…' : 'Save integration settings'}</button>
          </form>
        </SectionCard>

        <SectionCard
          title="Sync health"
          description="Inbox/outbox queue counts and recent failures."
          action={<Badge tone={healthTone(health?.status)}>{health?.status || 'unknown'}</Badge>}
          bodyClassName="space-y-3 p-5 text-xs"
        >
          {health && (
            <>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-xl bg-surface-2 p-2"><p className="text-muted">Auto-dial</p><p className="font-semibold text-ink">{health.auto_dial_enabled ? 'Enabled' : 'Disabled'}</p></div>
                <div className="rounded-xl bg-surface-2 p-2"><p className="text-muted">Linked leads</p><p className="font-semibold text-ink">{health.link_count}</p></div>
              </div>
              <div><p className="mb-1 font-semibold text-muted">Inbox</p><p className="font-mono text-[11px] text-ink-soft">{JSON.stringify(health.inbox_counts)}</p></div>
              <div><p className="mb-1 font-semibold text-muted">Outbox</p><p className="font-mono text-[11px] text-ink-soft">{JSON.stringify(health.outbox_counts)}</p></div>
              {health.recent_failures?.length > 0 && (
                <ul className="space-y-1 rounded-xl bg-rose-50 p-2 text-rose-800">
                  {health.recent_failures.slice(0, 5).map((failure) => <li key={`${failure.kind}-${failure.id}`}>{failure.kind}: {failure.event_type} — {failure.last_error}</li>)}
                </ul>
              )}
              <p className="text-muted">Checked {formatDateTime(health.checked_at)}</p>
            </>
          )}
        </SectionCard>

        <SectionCard title="Event processing" description="Run pending inbox/outbox processing or replay dead-letter events." bodyClassName="space-y-3 p-5">
          {status && !status.live_calling_enabled && <Notice tone="warning">Live calling is operator-held; CRM sync still runs, but automatic outbound calls will honor playback/dispatch guards.</Notice>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-secondary" disabled={Boolean(busyKey)} onClick={() => void processEvents()}><RefreshCw size={14} /> {busyKey === 'process' ? 'Processing…' : 'Process pending events'}</button>
            <button type="button" className="btn-secondary" disabled={Boolean(busyKey)} onClick={() => void replayDeadLetters()}>Replay dead letters</button>
          </div>
          <p className="text-xs text-muted">Events remain idempotent and retried safely; failures are visible in health and audit records.</p>
        </SectionCard>
      </div>

      <SectionCard
        title="Assessment automation policies"
        description="Policies map approved call outcomes to CRM score evidence, lead status changes, assignment, and follow-up tasks."
        action={<button type="button" className="btn-primary" onClick={openCreatePolicy}><Plus size={14} /> New policy</button>}
      >
        {!policies.length ? <InlineEmpty title="No automation policies" description="Create a policy for an outcome such as qualified or callback_requested." /> : (
          <DataTable columns={['Policy', 'Outcome', 'Thresholds', 'CRM effects', 'Status', 'Actions']}>
            {policies.map((policy) => (
              <tr key={policy.id}>
                <td className="px-5 py-3">
                  <p className="font-semibold text-ink">{policy.name}</p>
                  {policy.description && <p className="mt-0.5 max-w-xs text-xs text-muted">{policy.description}</p>}
                  <p className="mt-0.5 text-[11px] text-muted">Priority {policy.priority}</p>
                </td>
                <td className="px-5 py-3"><Badge>{policy.outcome}</Badge></td>
                <td className="px-5 py-3 text-xs text-muted">
                  <p>confidence ≥ {Math.round(policy.min_confidence * 100)}%</p>
                  <p>score ≥ {policy.min_qualification_score}</p>
                </td>
                <td className="px-5 py-3 text-xs text-muted">
                  <p>Score evidence: {policy.add_score_evidence ? 'yes' : 'no'}</p>
                  {policy.target_lead_status && <p>Status → {policy.target_lead_status}</p>}
                  <p>Auto-assign: {policy.auto_assign ? (policy.respect_existing_owner ? 'yes, keep owner' : 'yes, reassign') : 'no'}</p>
                  <p>Follow-up: {policy.create_follow_up ? `${policy.follow_up_sla_minutes}m SLA` : 'none'}</p>
                </td>
                <td className="px-5 py-3"><Badge tone={policy.enabled ? 'positive' : 'neutral'}>{policy.enabled ? 'enabled' : 'disabled'}</Badge></td>
                <td className="px-5 py-3">
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className="btn-secondary" onClick={() => openEditPolicy(policy)}>Edit</button>
                    <button type="button" className="btn-secondary text-rose-600" disabled={busyKey === `policy-${policy.id}`} onClick={() => void deletePolicy(policy)}><Trash2 size={14} /></button>
                  </div>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <div className="mt-5 grid gap-5 xl:grid-cols-2">
        <SectionCard title="CRM follow-ups" description="Tasks created by approved automation policies. Update status or priority as work progresses." bodyClassName="p-5">
          {followUpError && <div className="mb-3"><RequestError>{followUpError}</RequestError></div>}
          {!followUps.length ? <p className="text-sm text-muted">No CRM follow-ups yet. They are created after an eligible assessment is approved and processed.</p> : (
            <div className="space-y-3">
              {openFollowUps.map((item) => (
                <div key={item.id} className="rounded-xl border border-line bg-surface-2 p-3 text-xs">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="font-semibold text-ink">{item.subject}</p>
                      <p className="mt-0.5 text-muted">Lead {item.lead_id.slice(0, 8)} · {item.task_type} · due {formatDateTime(item.due_at)}</p>
                      {item.notes && <p className="mt-1 text-ink-soft">{item.notes}</p>}
                    </div>
                    <Badge tone={item.status === 'escalated' ? 'danger' : item.status === 'in_progress' ? 'info' : 'warning'}>{item.status}</Badge>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <select className="input h-8 w-32 py-1 text-xs" aria-label="Follow-up status" value={item.status} disabled={busyKey === `followup-${item.id}`} onChange={(event) => void updateFollowUp(item, { status: event.target.value })}>
                      {FOLLOW_UP_STATUSES.map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                    <select className="input h-8 w-28 py-1 text-xs" aria-label="Follow-up priority" value={item.priority} disabled={busyKey === `followup-${item.id}`} onChange={(event) => void updateFollowUp(item, { priority: event.target.value })}>
                      {PRIORITIES.map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                    <button type="button" className="btn-secondary h-8 py-1 text-xs" disabled={busyKey === `followup-${item.id}`} onClick={() => void updateFollowUp(item, { status: 'completed' })}>Mark completed</button>
                  </div>
                </div>
              ))}
              {closedFollowUps.length > 0 && (
                <details className="rounded-xl border border-line p-3 text-xs">
                  <summary className="cursor-pointer font-semibold text-muted">Closed follow-ups ({closedFollowUps.length})</summary>
                  <div className="mt-2 space-y-2">
                    {closedFollowUps.map((item) => (
                      <div key={item.id} className="flex items-center justify-between gap-2 text-muted">
                        <span>{item.subject} · {item.status}</span>
                        <span>{formatDateTime(item.updated_at)}</span>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </div>
          )}
        </SectionCard>

        <SectionCard title="Recent CRM automation actions" description="Audit history of policy actions applied to leads and calls." bodyClassName="max-h-[36rem] overflow-auto p-5">
          {!actions.length ? <p className="text-sm text-muted">No CRM automation actions recorded yet.</p> : (
            <div className="space-y-2">
              {actions.map((action) => (
                <div key={action.id} className="rounded-xl bg-surface-2 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-semibold text-ink">{action.action_type}</p>
                    <Badge>{action.status}</Badge>
                  </div>
                  <p className="mt-1 text-muted">Lead {action.lead_id?.slice(0, 8) || '—'} · call {action.call_id?.slice(0, 8) || '—'} · outcome {action.outcome || '—'}</p>
                  {action.reason && <p className="mt-1 text-ink-soft">{action.reason}</p>}
                  <p className="mt-1 text-muted">{formatDateTime(action.created_at)}</p>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      </div>

      <Modal
        open={policyOpen}
        onClose={() => setPolicyOpen(false)}
        title={editingPolicyId ? 'Edit automation policy' : 'Create automation policy'}
        description="Only outcomes meeting the confidence and qualification thresholds apply. CRM remains authoritative for lead scoring, pipeline, assignment, and tasks."
        size="lg"
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setPolicyOpen(false)}>Cancel</button>
            <button type="submit" form="crm-policy-form" className="btn-primary" disabled={busyKey === 'policy'}>{busyKey === 'policy' ? 'Saving…' : 'Save policy'}</button>
          </>
        )}
      >
        <form id="crm-policy-form" className="grid gap-3 sm:grid-cols-2" onSubmit={savePolicy}>
          <label className="text-xs font-semibold text-ink-soft">
            Policy name
            <input className="input mt-1" required value={policyForm.name} onChange={(event) => setPolicyForm((current) => ({ ...current, name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Call outcome
            <select className="input mt-1" value={policyForm.outcome} onChange={(event) => setPolicyForm((current) => ({ ...current, outcome: event.target.value }))}>
              {OUTCOMES.map((outcome) => <option key={outcome} value={outcome}>{outcome}</option>)}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Minimum confidence (0–1)
            <input className="input mt-1" type="number" min="0" max="1" step="0.01" value={policyForm.min_confidence} onChange={(event) => setPolicyForm((current) => ({ ...current, min_confidence: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Minimum qualification score (0–100)
            <input className="input mt-1" type="number" min="0" max="100" value={policyForm.min_qualification_score} onChange={(event) => setPolicyForm((current) => ({ ...current, min_qualification_score: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Target lead status (optional)
            <input className="input mt-1" placeholder="e.g. contacted (cannot be won/lost/converted/closed)" value={policyForm.target_lead_status} onChange={(event) => setPolicyForm((current) => ({ ...current, target_lead_status: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Priority
            <input className="input mt-1" type="number" value={policyForm.priority} onChange={(event) => setPolicyForm((current) => ({ ...current, priority: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Description
            <textarea className="input mt-1 min-h-16" value={policyForm.description} onChange={(event) => setPolicyForm((current) => ({ ...current, description: event.target.value }))} />
          </label>
          <div className="grid gap-2 rounded-xl bg-surface-2 p-3 text-xs sm:col-span-2 sm:grid-cols-2">
            {[
              ['enabled', 'Policy enabled'],
              ['add_score_evidence', 'Add assessment evidence to lead score'],
              ['auto_assign', 'Auto-assign eligible lead'],
              ['respect_existing_owner', 'Keep existing owner when assigned'],
              ['create_follow_up', 'Create CRM follow-up task'],
            ].map(([field, label]) => (
              <label key={field} className="flex items-center gap-2 text-ink-soft">
                <input type="checkbox" checked={Boolean(policyForm[field])} onChange={(event) => setPolicyForm((current) => ({ ...current, [field]: event.target.checked }))} />
                {label}
              </label>
            ))}
          </div>
          <label className="text-xs font-semibold text-ink-soft">
            Follow-up SLA minutes
            <input className="input mt-1" type="number" min="5" max="43200" value={policyForm.follow_up_sla_minutes} onChange={(event) => setPolicyForm((current) => ({ ...current, follow_up_sla_minutes: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Callback SLA minutes
            <input className="input mt-1" type="number" min="5" max="10080" value={policyForm.callback_sla_minutes} onChange={(event) => setPolicyForm((current) => ({ ...current, callback_sla_minutes: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Escalation minutes
            <input className="input mt-1" type="number" min="5" max="43200" value={policyForm.escalation_minutes} onChange={(event) => setPolicyForm((current) => ({ ...current, escalation_minutes: event.target.value }))} />
          </label>
          {policyError && <p role="alert" className="text-xs font-semibold text-rose-700 sm:col-span-2">{policyError}</p>}
        </form>
      </Modal>
    </div>
  )
}
