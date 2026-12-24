import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Bot, Megaphone, PhoneCall, ShieldAlert } from 'lucide-react'
import { Badge, LoadingBlock, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, formatDuration } from '../../lib/aiCalling'
import { CallingPageHeader, InlineEmpty, MetricCard, Notice, RequestError } from './shared'

function quickLink(to, label, description, Icon) {
  return (
    <Link key={to} to={to} className="group rounded-xl border border-line bg-surface-2 p-3 transition hover:border-primary/30 hover:bg-surface">
      <div className="flex items-center gap-2 text-sm font-semibold text-ink">
        <Icon size={15} className="text-primary" />
        {label}
        <ArrowRight size={13} className="ml-auto text-muted transition group-hover:translate-x-0.5" />
      </div>
      <p className="mt-1 text-[11px] text-muted">{description}</p>
    </Link>
  )
}

export default function OverviewPage() {
  const [data, setData] = useState({})
  const [errors, setErrors] = useState({})
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)

  const refresh = useCallback(async () => {
    setRefreshing(true)
    const [status, health, usage, agents, campaigns, calls, assessments, followUps] = await Promise.allSettled([
      api.get('/ai-calling/status'),
      api.get('/ai-calling/integrations/crm/health'),
      api.get('/ai-calling/usage', { params: { days: 30 } }),
      api.get('/ai-calling/agents'),
      api.get('/ai-calling/campaigns'),
      api.get('/ai-calling/calls', { params: { limit: 50 } }),
      api.get('/ai-calling/assessments', { params: { limit: 50 } }),
      api.get('/ai-calling/integrations/crm/follow-ups', { params: { status: 'open', limit: 50 } }),
    ])
    const results = { status, health, usage, agents, campaigns, calls, assessments, followUps }
    const next = {}
    const nextErrors = {}
    for (const [key, result] of Object.entries(results)) {
      if (result.status === 'fulfilled') next[key] = result.value.data
      else nextErrors[key] = apiErrorMessage(result.reason)
    }
    setData(next)
    setErrors(nextErrors)
    setLoading(false)
    setRefreshing(false)
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const status = data.status
  const health = data.health
  const usage = data.usage
  const calls = data.calls || []
  const pendingReview = (data.assessments || []).filter((item) => item.requires_human_review && !item.review_decision).length

  return (
    <div data-testid="ai-calling-overview">
      <CallingPageHeader
        title="AI Calling overview"
        description="Calling readiness, monthly usage, CRM integration health, and recent activity for this workspace."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      {loading && <LoadingBlock label="Loading AI Calling overview…" />}
      {errors.status && <RequestError>{errors.status}</RequestError>}
      {status && !status.live_calling_enabled && (
        <Notice tone="warning">
          Live provider calls are held by deployment safeguards. No live carrier calls will be dispatched.
          {(status.live_calling_blockers || []).map((blocker) => <p key={blocker} className="mt-1">{blocker}.</p>)}
        </Notice>
      )}
      {status && (
        <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <MetricCard label="Calling mode" value={status.mode === 'crm_integrated' ? 'CRM integrated' : 'Standalone'} hint={status.enabled ? 'Module entitlement active' : 'Module disabled'} />
          <MetricCard label="Live calling" value={status.live_calling_enabled ? 'Ready' : 'Held by operator'} hint={status.live_calling_enabled ? 'Provider runtime can dispatch' : 'Operator gates remain off'} />
          <MetricCard label="CRM connector" value={status.crm_integration_enabled ? 'Enabled' : 'Disabled'} hint={health?.status ? `Health: ${health.status}` : 'Optional connector'} />
          <MetricCard label="Calls · 30 days" value={usage ? usage.total_calls : '—'} hint={usage ? `${usage.connected_minutes} connected minutes` : 'Usage summary'} />
        </div>
      )}
      {usage && (
        <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <MetricCard label="Completed calls" value={usage.completed_calls} hint={`${usage.connected_calls} connected`} />
          <MetricCard label="Active calls" value={usage.active_calls} hint="Queued, scheduled, ringing, or in progress" />
          <MetricCard label="Assessments" value={usage.assessment_count} hint={`${usage.assessments_pending_review} awaiting review`} />
          <MetricCard label="Failed attempts" value={usage.failed_calls} hint="Provider failures and no-answer outcomes" />
        </div>
      )}
      {errors.usage && <RequestError>{errors.usage}</RequestError>}

      <div className="mb-5 grid gap-5 xl:grid-cols-3">
        <SectionCard title="Operations" description="Jump directly to a workspace workflow." bodyClassName="grid gap-2 p-5">
          {quickLink('/ai-calling/agents', 'Agents & versions', 'Create and publish voice agents', Bot)}
          {quickLink('/ai-calling/campaigns', 'Bulk campaigns', 'Import numbers and schedule calls', Megaphone)}
          {quickLink('/ai-calling/calls', 'Call history', 'Transcripts, events, assessments', PhoneCall)}
        </SectionCard>

        <SectionCard
          title="CRM integration health"
          description="Queue health and failed synchronization events."
          bodyClassName="p-5"
        >
          {errors.health && <RequestError>{errors.health}</RequestError>}
          {health ? (
            <>
              <div className="mb-4 flex flex-wrap items-center gap-3 text-xs">
                <Badge tone={health.status === 'healthy' ? 'positive' : health.status === 'disabled' ? 'neutral' : 'warning'}>{health.status}</Badge>
                <span className="text-muted">Auto-dial {health.auto_dial_enabled ? 'enabled' : 'disabled'}</span>
                <span className="text-muted">{health.link_count} CRM links</span>
              </div>
              {health.recent_failures?.length > 0 ? (
                <ul className="space-y-2">
                  {health.recent_failures.slice(0, 4).map((failure) => (
                    <li key={`${failure.kind}-${failure.id}`} className="rounded-xl bg-surface-2 p-3 text-xs">
                      <span className="font-semibold text-ink">{failure.event_type}</span>
                      <span className="ml-2 text-rose-700">{failure.last_error}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="text-sm text-muted">No recent failed CRM events.</p>}
              <Link to="/ai-calling/integration" className="btn-secondary mt-4 inline-flex">Open CRM integration</Link>
            </>
          ) : !errors.health && !loading && <InlineEmpty title="No health data" description="CRM integration health will appear here." icon={ShieldAlert} />}
        </SectionCard>

        <SectionCard title="Review queue" description="Items requiring operator attention." bodyClassName="space-y-3 p-5 text-sm">
          <div className="flex items-center justify-between rounded-xl bg-surface-2 p-3">
            <span className="text-muted">Assessments awaiting review</span>
            <span className="font-bold text-ink">{pendingReview}</span>
          </div>
          <div className="flex items-center justify-between rounded-xl bg-surface-2 p-3">
            <span className="text-muted">Open CRM follow-ups</span>
            <span className="font-bold text-ink">{(data.followUps || []).length}</span>
          </div>
          <div className="flex items-center justify-between rounded-xl bg-surface-2 p-3">
            <span className="text-muted">Agents</span>
            <span className="font-bold text-ink">{(data.agents || []).length}</span>
          </div>
          <div className="flex items-center justify-between rounded-xl bg-surface-2 p-3">
            <span className="text-muted">Campaigns</span>
            <span className="font-bold text-ink">{(data.campaigns || []).length}</span>
          </div>
          <Link to="/ai-calling/assessments" className="btn-secondary inline-flex">Open assessments</Link>
        </SectionCard>
      </div>

      <SectionCard
        title="Recent calls"
        description="Latest call attempts across all agents and campaigns."
        action={<Link to="/ai-calling/calls" className="btn-secondary">View all</Link>}
        bodyClassName="divide-y divide-line"
      >
        {errors.calls && <div className="p-5"><RequestError>{errors.calls}</RequestError></div>}
        {calls.length ? calls.slice(0, 6).map((call) => (
          <div key={call.id} className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
            <div>
              <p className="font-semibold text-ink">{call.to_number} <span className="font-normal text-muted">· {call.direction}</span></p>
              <p className="text-xs text-muted">{formatDateTime(call.created_at)} · {formatDuration(call.duration_seconds)} · {call.provider}</p>
            </div>
            <div className="flex items-center gap-2">
              <Badge tone={call.status === 'completed' ? 'positive' : call.error_code ? 'danger' : 'neutral'}>{call.status}</Badge>
              <Link to={`/ai-calling/calls/${call.id}`} className="btn-secondary">Open</Link>
            </div>
          </div>
        )) : !loading && <InlineEmpty title="No calls yet" description="Queued, scheduled, and completed calls appear here." icon={PhoneCall} />}
      </SectionCard>
    </div>
  )
}
