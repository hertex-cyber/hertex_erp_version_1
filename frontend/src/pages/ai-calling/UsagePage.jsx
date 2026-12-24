import { useCallback, useEffect, useMemo, useState } from 'react'
import { BarChart3 } from 'lucide-react'
import { SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, formatDuration } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const PERIODS = [7, 30, 90, 180, 365]

export default function UsagePage() {
  const [usage, setUsage] = useState(null)
  const [days, setDays] = useState(30)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const response = await api.get('/ai-calling/usage', { params: { days } })
      setUsage(response.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [days])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const maxDayCalls = useMemo(() => Math.max(1, ...((usage?.by_day || []).map((day) => day.calls))), [usage])
  const sortedDays = useMemo(() => [...(usage?.by_day || [])].sort((left, right) => right.date.localeCompare(left.date)), [usage])
  const sortedAgents = useMemo(() => [...(usage?.by_agent || [])].sort((left, right) => right.calls - left.calls), [usage])

  return (
    <div>
      <CallingPageHeader
        title="Usage & analytics"
        description="Calling volume, connected minutes, assessment review status, and per-agent usage for the selected period."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={(
          <select className="input w-36" aria-label="Usage period" value={days} onChange={(event) => setDays(Number(event.target.value))}>
            {PERIODS.map((period) => <option key={period} value={period}>Last {period} days</option>)}
          </select>
        )}
      />
      {loading && <p className="mb-4 text-sm text-muted">Loading usage analytics…</p>}
      <RequestError>{error}</RequestError>
      {usage && (
        <>
          <Notice tone="info">
            Generated {formatDateTime(usage.generated_at)} for the last {usage.period_days} days. {usage.cost_note}
          </Notice>
          <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Total calls</p><p className="mt-1 text-xl font-bold text-ink">{usage.total_calls}</p><p className="mt-1 text-[11px] text-muted">{usage.active_calls} active · {usage.failed_calls} failed</p></div>
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Completed calls</p><p className="mt-1 text-xl font-bold text-emerald-700">{usage.completed_calls}</p><p className="mt-1 text-[11px] text-muted">{usage.connected_calls} connected</p></div>
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Connected minutes</p><p className="mt-1 text-xl font-bold text-ink">{usage.connected_minutes}</p><p className="mt-1 text-[11px] text-muted">{formatDuration(usage.total_duration_seconds)} recorded duration</p></div>
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Average duration</p><p className="mt-1 text-xl font-bold text-ink">{formatDuration(Math.round(usage.average_duration_seconds))}</p><p className="mt-1 text-[11px] text-muted">across all recorded calls</p></div>
          </div>
          <div className="mb-5 grid gap-4 sm:grid-cols-3">
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Assessments</p><p className="mt-1 text-xl font-bold text-ink">{usage.assessment_count}</p></div>
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Awaiting review</p><p className="mt-1 text-xl font-bold text-amber-700">{usage.assessments_pending_review}</p></div>
            <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Reviewed</p><p className="mt-1 text-xl font-bold text-emerald-700">{usage.assessments_reviewed}</p></div>
          </div>

          <div className="mb-5 grid gap-5 xl:grid-cols-2">
            <SectionCard title="Calls by agent" description="Volume and duration per agent for the selected period.">
              {!sortedAgents.length ? <InlineEmpty icon={BarChart3} title="No agent usage" description="Agent usage appears after calls are created." /> : (
                <DataTable columns={['Agent', 'Calls', 'Completed', 'Duration']}>
                  {sortedAgents.map((item) => (
                    <tr key={item.agent_id}>
                      <td className="px-5 py-3 text-xs font-semibold text-ink">{item.agent_name}</td>
                      <td className="px-5 py-3 text-xs text-ink-soft">{item.calls}</td>
                      <td className="px-5 py-3 text-xs text-ink-soft">{item.completed_calls}</td>
                      <td className="px-5 py-3 text-xs text-ink-soft">{formatDuration(item.duration_seconds)}</td>
                    </tr>
                  ))}
                </DataTable>
              )}
            </SectionCard>

            <SectionCard title="Daily trend" description="Calls per day, latest first." bodyClassName="p-5">
              {!sortedDays.length ? <p className="text-sm text-muted">No daily activity in this period.</p> : (
                <div className="max-h-96 space-y-2 overflow-auto">
                  {sortedDays.map((day) => (
                    <div key={day.date} className="grid grid-cols-[5.5rem_1fr_auto] items-center gap-3 text-xs">
                      <span className="text-muted">{day.date}</span>
                      <div className="h-2 overflow-hidden rounded-full bg-surface-2">
                        <div className="h-full rounded-full bg-primary" style={{ width: `${Math.max(3, (day.calls / maxDayCalls) * 100)}%` }} />
                      </div>
                      <span className="whitespace-nowrap text-muted">{day.calls} calls · {formatDuration(day.duration_seconds)}</span>
                    </div>
                  ))}
                </div>
              )}
            </SectionCard>
          </div>
        </>
      )}
    </div>
  )
}
