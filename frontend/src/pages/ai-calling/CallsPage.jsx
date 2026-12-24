import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { PhoneCall } from 'lucide-react'
import { Badge, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, formatDuration } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const CALL_STATUSES = ['queued', 'scheduled', 'ringing', 'in_progress', 'completed', 'failed', 'busy', 'no_answer', 'cancelled', 'voicemail']

function statusTone(call) {
  if (call.error_code || call.status === 'failed') return 'danger'
  if (call.status === 'completed') return 'positive'
  if (['queued', 'scheduled', 'ringing', 'in_progress'].includes(call.status)) return 'info'
  return 'neutral'
}

export default function CallsPage() {
  const [calls, setCalls] = useState([])
  const [agents, setAgents] = useState([])
  const [filters, setFilters] = useState({ status: '', agent_id: '', provider: '' })
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const params = { limit: 500 }
      if (filters.status) params.status = filters.status
      if (filters.agent_id) params.agent_id = filters.agent_id
      if (filters.provider) params.provider = filters.provider
      const [callResponse, agentResponse] = await Promise.all([
        api.get('/ai-calling/calls', { params }),
        api.get('/ai-calling/agents'),
      ])
      setCalls(callResponse.data)
      setAgents(agentResponse.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [filters])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const stats = useMemo(() => calls.reduce((accumulator, call) => {
    accumulator.total += 1
    if (['queued', 'scheduled', 'ringing', 'in_progress'].includes(call.status)) accumulator.active += 1
    if (call.status === 'completed') accumulator.completed += 1
    if (call.error_code || call.status === 'failed') accumulator.failed += 1
    return accumulator
  }, { total: 0, active: 0, completed: 0, failed: 0 }), [calls])

  const providers = useMemo(() => [...new Set(calls.map((call) => call.provider).filter(Boolean))], [calls])
  const agentName = (id) => agents.find((agent) => agent.id === id)?.name || id.slice(0, 8)

  return (
    <div>
      <CallingPageHeader
        title="Call history"
        description="Track queued, active, completed, and failed calling attempts with transcript and assessment links."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      <Notice tone="info">Use the Test Calls page to dispatch a verified test call. Call records update as provider webhooks and worker jobs progress.</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Calls shown</p><p className="mt-1 text-xl font-bold text-ink">{stats.total}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Active</p><p className="mt-1 text-xl font-bold text-sky-700">{stats.active}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Completed</p><p className="mt-1 text-xl font-bold text-emerald-700">{stats.completed}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Failed / no answer</p><p className="mt-1 text-xl font-bold text-rose-700">{stats.failed}</p></div>
      </div>

      <SectionCard
        title="Calls"
        description="Newest calls first. Select a call to inspect job state, event timeline, transcript, and assessment."
        action={(
          <div className="flex flex-wrap gap-2">
            <select className="input w-36" aria-label="Filter calls by status" value={filters.status} onChange={(event) => setFilters((current) => ({ ...current, status: event.target.value }))}>
              <option value="">All statuses</option>
              {CALL_STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
            </select>
            <select className="input w-44" aria-label="Filter calls by agent" value={filters.agent_id} onChange={(event) => setFilters((current) => ({ ...current, agent_id: event.target.value }))}>
              <option value="">All agents</option>
              {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
            </select>
            <select className="input w-32" aria-label="Filter calls by provider" value={filters.provider} onChange={(event) => setFilters((current) => ({ ...current, provider: event.target.value }))}>
              <option value="">All providers</option>
              {providers.map((provider) => <option key={provider} value={provider}>{provider}</option>)}
            </select>
          </div>
        )}
      >
        {loading ? <p className="p-5 text-sm text-muted">Loading calls…</p> : !calls.length ? (
          <InlineEmpty icon={PhoneCall} title="No calls found" description="Adjust filters or dispatch a test call to create the first call record." />
        ) : (
          <DataTable columns={['Destination', 'Agent / version', 'Status', 'Provider', 'Duration', 'Created', '']}>
            {calls.map((call) => (
              <tr key={call.id} className="hover:bg-surface-2/50">
                <td className="px-5 py-3">
                  <p className="font-mono text-xs font-semibold text-ink">{call.to_number}</p>
                  <p className="text-[11px] text-muted">from {call.from_number || 'default'} · attempt {call.attempt_number} · {call.direction}</p>
                </td>
                <td className="px-5 py-3 text-xs text-ink-soft">
                  <p className="font-semibold text-ink">{agentName(call.agent_id)}</p>
                  <p className="text-muted">v{call.agent_version_number}</p>
                </td>
                <td className="px-5 py-3">
                  <Badge tone={statusTone(call)}>{call.status}</Badge>
                  {call.error_message && <p className="mt-1 max-w-48 truncate text-[11px] text-rose-700" title={call.error_message}>{call.error_message}</p>}
                </td>
                <td className="px-5 py-3 text-xs text-muted">{call.provider}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDuration(call.duration_seconds)}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDateTime(call.created_at)}</td>
                <td className="px-5 py-3"><Link to={`/ai-calling/calls/${call.id}`} className="btn-secondary">Open</Link></td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>
    </div>
  )
}
