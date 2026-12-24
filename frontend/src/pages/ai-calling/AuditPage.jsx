import { useCallback, useEffect, useMemo, useState } from 'react'
import { History, Search } from 'lucide-react'
import { SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

export default function AuditPage() {
  const [events, setEvents] = useState([])
  const [limit, setLimit] = useState(200)
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const response = await api.get('/ai-calling/audit-events', { params: { limit } })
      setEvents(response.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [limit])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return events
    return events.filter((event) => [
      event.action,
      event.entity_type,
      event.entity_id,
      event.correlation_id,
      JSON.stringify(event.payload || {}),
    ].some((value) => String(value || '').toLowerCase().includes(needle)))
  }, [events, query])

  const actionCount = useMemo(() => new Set(events.map((event) => event.action)).size, [events])

  return (
    <div>
      <CallingPageHeader
        title="Audit trail"
        description="Trace tenant-scoped configuration, agent publishing, campaign dispatch, transcript/assessment activity, and reviews."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={(
          <select className="input w-32" aria-label="Audit event limit" value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
            {[50, 100, 200, 500].map((value) => <option key={value} value={value}>Latest {value}</option>)}
          </select>
        )}
      />
      <Notice tone="info">Audit records are append-only. Sensitive provider credentials and API keys are never included in payloads.</Notice>
      <RequestError>{error}</RequestError>

      <SectionCard
        title="Audit events"
        description={`${filtered.length} of ${events.length} events shown across ${actionCount} action types.`}
        action={(
          <div className="relative w-full max-w-64">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <input className="input pl-9" placeholder="Search action, entity, payload…" value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
        )}
      >
        {loading ? <p className="p-5 text-sm text-muted">Loading audit events…</p> : !filtered.length ? (
          <InlineEmpty icon={History} title={events.length ? 'No matching audit events' : 'No audit events yet'} description={events.length ? 'Adjust your search.' : 'Configuration and calling activity will appear here.'} />
        ) : (
          <DataTable columns={['Time', 'Action', 'Entity', 'Correlation', 'Payload']}>
            {filtered.map((event) => (
              <tr key={event.id} className="align-top">
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDateTime(event.created_at)}</td>
                <td className="px-5 py-3 text-xs font-semibold text-ink">{event.action}</td>
                <td className="px-5 py-3 text-xs text-muted">
                  <p>{event.entity_type}</p>
                  {event.entity_id && <p className="font-mono text-[11px]">{event.entity_id}</p>}
                </td>
                <td className="px-5 py-3 font-mono text-[11px] text-muted">{event.correlation_id || '—'}</td>
                <td className="px-5 py-3">
                  <details>
                    <summary className="cursor-pointer text-xs text-primary">Inspect payload</summary>
                    <pre className="mt-2 max-h-56 max-w-xl overflow-auto rounded-lg bg-surface-2 p-2 text-[11px]">{JSON.stringify(event.payload || {}, null, 2)}</pre>
                  </details>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>
    </div>
  )
}
