import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Bot, Plus, Search, Trash2 } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { AGENT_VOICES, emptyAgentConfig, formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, InlineEmpty, Notice, RequestError } from './shared'

const blankForm = {
  name: '',
  description: '',
  business_name: '',
  identity_disclosure: '',
  calling_objective: '',
  voice: 'default',
}

export default function AgentsPage() {
  const navigate = useNavigate()
  const [agents, setAgents] = useState([])
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [creating, setCreating] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [form, setForm] = useState(blankForm)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const response = await api.get('/ai-calling/agents')
      setAgents(response.data)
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

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return agents
    return agents.filter((agent) =>
      [agent.name, agent.description, agent.status].some((value) => String(value || '').toLowerCase().includes(needle)),
    )
  }, [agents, query])

  const createAgent = async (event) => {
    event.preventDefault()
    setCreating(true)
    setError('')
    try {
      const config = {
        ...emptyAgentConfig(),
        business_name: form.business_name,
        identity_disclosure: form.identity_disclosure,
        calling_objective: form.calling_objective,
        voice: form.voice,
        system_instructions: form.calling_objective,
      }
      const response = await api.post('/ai-calling/agents', {
        name: form.name,
        description: form.description || null,
        config,
      })
      setModalOpen(false)
      setForm(blankForm)
      navigate(`/ai-calling/agents/${response.data.id}`)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setCreating(false)
    }
  }

  const publishAgent = async (agent) => {
    setBusyId(agent.id)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/agents/${agent.id}/publish`, {})
      setNotice(`Published ${agent.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  const deleteAgent = async (agent) => {
    if (!window.confirm(`Archive agent "${agent.name}"? It will no longer be available for new calls.`)) return
    setBusyId(agent.id)
    setError('')
    setNotice('')
    try {
      await api.delete(`/ai-calling/agents/${agent.id}`)
      setNotice(`Archived ${agent.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="AI agents"
        description="Build reusable voice agents, manage immutable versions, publish drafts, and inspect version history."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={(
          <button type="button" className="btn-primary" onClick={() => { setError(''); setModalOpen(true) }}>
            <Plus size={15} /> New agent
          </button>
        )}
      />
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>
      <SectionCard
        title="Agent library"
        description={`${agents.length} active agent${agents.length === 1 ? '' : 's'} in this workspace.`}
        action={(
          <div className="relative w-full max-w-64">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <input className="input pl-9" placeholder="Search agents…" value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
        )}
        bodyClassName="divide-y divide-line"
      >
        {loading && <p className="p-5 text-sm text-muted">Loading agents…</p>}
        {!loading && filtered.length === 0 && (
          <InlineEmpty
            icon={Bot}
            title={agents.length ? 'No matching agents' : 'No agents yet'}
            description={agents.length ? 'Adjust your search.' : 'Create an agent draft to configure identity, questions, knowledge, and compliance.'}
          />
        )}
        {filtered.map((agent) => (
          <div key={agent.id} className="flex flex-wrap items-center justify-between gap-4 p-5">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Link to={`/ai-calling/agents/${agent.id}`} className="text-sm font-bold text-ink hover:text-primary">{agent.name}</Link>
                <Badge tone={agent.status === 'active' ? 'positive' : 'warning'}>{agent.status}</Badge>
                {agent.published_version_number && <Badge tone="positive">published v{agent.published_version_number}</Badge>}
                {agent.draft_version_number && <Badge tone="warning">draft v{agent.draft_version_number}</Badge>}
              </div>
              {agent.description && <p className="mt-1 max-w-2xl text-xs text-muted">{agent.description}</p>}
              <p className="mt-1 text-[11px] text-muted">Latest v{agent.latest_version_number} · Updated {formatDateTime(agent.updated_at)}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link to={`/ai-calling/agents/${agent.id}`} className="btn-secondary">Open editor</Link>
              {agent.draft_version_number && (
                <button type="button" className="btn-secondary" disabled={busyId === agent.id} onClick={() => void publishAgent(agent)}>
                  {busyId === agent.id ? 'Publishing…' : `Publish v${agent.draft_version_number}`}
                </button>
              )}
              <button type="button" className="btn-secondary text-rose-600" disabled={busyId === agent.id} onClick={() => void deleteAgent(agent)}>
                <Trash2 size={14} /> Archive
              </button>
            </div>
          </div>
        ))}
      </SectionCard>

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Create AI agent"
        description="Start with the essentials. You can configure questions, knowledge, recording, and version history in the editor."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setModalOpen(false)}>Cancel</button>
            <button type="submit" form="new-agent-form" className="btn-primary" disabled={creating}>{creating ? 'Creating…' : 'Create draft'}</button>
          </>
        )}
      >
        <form id="new-agent-form" className="grid gap-3 sm:grid-cols-2" onSubmit={createAgent}>
          <label className="text-xs font-semibold text-ink-soft">
            Agent name
            <input className="input mt-1" required maxLength={160} value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Voice
            <select className="input mt-1" value={form.voice} onChange={(event) => setForm((current) => ({ ...current, voice: event.target.value }))}>
              {AGENT_VOICES.map((voice) => <option key={voice} value={voice}>{voice === 'default' ? 'Model default' : voice}</option>)}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Description
            <textarea className="input mt-1 min-h-16" maxLength={4000} value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Business name
            <input className="input mt-1" required value={form.business_name} onChange={(event) => setForm((current) => ({ ...current, business_name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            AI identity disclosure
            <input className="input mt-1" required value={form.identity_disclosure} onChange={(event) => setForm((current) => ({ ...current, identity_disclosure: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Calling objective
            <textarea className="input mt-1 min-h-20" required value={form.calling_objective} onChange={(event) => setForm((current) => ({ ...current, calling_objective: event.target.value }))} />
          </label>
        </form>
      </Modal>
    </div>
  )
}
