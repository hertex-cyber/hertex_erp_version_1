import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Megaphone, Plus } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const emptyForm = { name: '', description: '', agent_id: '', workflow_id: '', provider: 'sandbox', from_number: '' }

export default function CampaignsPage() {
  const navigate = useNavigate()
  const [campaigns, setCampaigns] = useState([])
  const [agents, setAgents] = useState([])
  const [workflows, setWorkflows] = useState([])
  const [providers, setProviders] = useState([])
  const [statusFilter, setStatusFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [form, setForm] = useState(emptyForm)
  const [formError, setFormError] = useState('')
  const [creating, setCreating] = useState(false)
  const [busyId, setBusyId] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const params = statusFilter ? { status: statusFilter } : {}
      const [campaignResponse, agentResponse, workflowResponse, providerResponse] = await Promise.all([
        api.get('/ai-calling/campaigns', { params }),
        api.get('/ai-calling/agents'),
        api.get('/ai-calling/workflows'),
        api.get('/ai-calling/providers').catch(() => ({ data: [] })),
      ])
      setCampaigns(campaignResponse.data)
      setAgents(agentResponse.data)
      setWorkflows(workflowResponse.data)
      setProviders(providerResponse.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [statusFilter])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const openCreate = () => {
    setForm({
      ...emptyForm,
      agent_id: agents.find((agent) => agent.published_version_number)?.id || agents[0]?.id || '',
      provider: providers.find((item) => item.connection?.provider === 'sandbox')?.name || 'sandbox',
    })
    setFormError('')
    setModalOpen(true)
  }

  const createCampaign = async (event) => {
    event.preventDefault()
    setCreating(true)
    setFormError('')
    try {
      const payload = {
        name: form.name,
        description: form.description || null,
        agent_id: form.agent_id,
        provider: form.provider || null,
        from_number: form.from_number || null,
        settings: {},
      }
      if (form.workflow_id) payload.workflow_id = form.workflow_id
      const response = await api.post('/ai-calling/campaigns', payload)
      setModalOpen(false)
      navigate(`/ai-calling/campaigns/${response.data.id}`)
    } catch (requestError) {
      setFormError(apiErrorMessage(requestError))
    } finally {
      setCreating(false)
    }
  }

  const pauseCampaign = async (campaign) => {
    setBusyId(campaign.id)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/campaigns/${campaign.id}/pause`, {})
      setNotice(`Paused ${campaign.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  const resumeCampaign = async (campaign) => {
    setBusyId(campaign.id)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/campaigns/${campaign.id}/resume`, {})
      setNotice(`Resumed ${campaign.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  const providerLabel = (providerName) => providers.find((item) => item.name === providerName)?.label || providerName || 'Auto'

  return (
    <div>
      <CallingPageHeader
        title="Bulk calling campaigns"
        description="Queue consent-verified contacts for an agent and workflow, add recipients in bulk, schedule, and control execution."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={<button type="button" className="btn-primary" onClick={openCreate}><Plus size={15} /> New campaign</button>}
      />
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>
      <SectionCard
        title="Campaigns"
        description={`${campaigns.length} campaign${campaigns.length === 1 ? '' : 's'} shown.`}
        action={(
          <select className="input w-44" aria-label="Filter campaigns by status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
            <option value="">All statuses</option>
            {['draft', 'scheduled', 'running', 'paused', 'completed', 'cancelled'].map((status) => <option key={status} value={status}>{status}</option>)}
          </select>
        )}
      >
        {loading ? <p className="p-5 text-sm text-muted">Loading campaigns…</p> : !campaigns.length ? (
          <InlineEmpty icon={Megaphone} title="No campaigns found" description="Create a campaign, add recipients or import numbers, then schedule it with a published agent." />
        ) : (
          <DataTable columns={['Campaign', 'Status', 'Agent / flow', 'Provider', 'Scheduled / updated', 'Actions']}>
            {campaigns.map((campaign) => (
              <tr key={campaign.id}>
                <td className="px-5 py-3">
                  <Link to={`/ai-calling/campaigns/${campaign.id}`} className="font-semibold text-ink hover:text-primary">{campaign.name}</Link>
                  {campaign.description && <p className="mt-1 max-w-xs truncate text-xs text-muted">{campaign.description}</p>}
                </td>
                <td className="px-5 py-3"><Badge tone={campaign.status === 'running' || campaign.status === 'completed' ? 'positive' : campaign.status === 'paused' ? 'warning' : campaign.status === 'cancelled' ? 'danger' : 'neutral'}>{campaign.status}</Badge></td>
                <td className="px-5 py-3 text-xs text-muted">
                  <p>Agent {agents.find((item) => item.id === campaign.agent_id)?.name || campaign.agent_id.slice(0, 8)}</p>
                  <p className="mt-0.5">{campaign.workflow_id ? `Workflow v${campaign.workflow_version_number || 'draft'}` : 'Agent-only flow'}</p>
                </td>
                <td className="px-5 py-3 text-xs text-muted">{providerLabel(campaign.provider)}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">
                  {campaign.scheduled_start_at ? `Start ${formatDateTime(campaign.scheduled_start_at)}` : 'Not scheduled'}
                  <p className="mt-0.5">Updated {formatDateTime(campaign.updated_at)}</p>
                </td>
                <td className="px-5 py-3">
                  <div className="flex flex-wrap gap-2">
                    <Link to={`/ai-calling/campaigns/${campaign.id}`} className="btn-secondary">Open</Link>
                    {campaign.status === 'paused' ? (
                      <button type="button" className="btn-secondary" disabled={busyId === campaign.id} onClick={() => void resumeCampaign(campaign)}>Resume</button>
                    ) : campaign.status === 'running' || campaign.status === 'scheduled' ? (
                      <button type="button" className="btn-secondary" disabled={busyId === campaign.id} onClick={() => void pauseCampaign(campaign)}>Pause</button>
                    ) : null}
                  </div>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Create campaign"
        description="Choose a calling agent and optional published workflow. You will add recipients and schedule the campaign on the next screen."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setModalOpen(false)}>Cancel</button>
            <button type="submit" form="new-campaign-form" className="btn-primary" disabled={creating}>{creating ? 'Creating…' : 'Create campaign'}</button>
          </>
        )}
      >
        <form id="new-campaign-form" className="grid gap-3 sm:grid-cols-2" onSubmit={createCampaign}>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Campaign name
            <input className="input mt-1" required maxLength={160} value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Description
            <textarea className="input mt-1 min-h-16" value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Agent
            <select className="input mt-1" required value={form.agent_id} onChange={(event) => setForm((current) => ({ ...current, agent_id: event.target.value }))}>
              <option value="">Select agent</option>
              {agents.map((agent) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name}{agent.published_version_number ? ` · published v${agent.published_version_number}` : ' · not published'}
                </option>
              ))}
            </select>
            {!agents.some((agent) => agent.published_version_number) && <span className="mt-1 block text-[11px] font-normal text-amber-700">Publish an agent version before scheduling a campaign.</span>}
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Workflow (optional)
            <select className="input mt-1" value={form.workflow_id} onChange={(event) => setForm((current) => ({ ...current, workflow_id: event.target.value }))}>
              <option value="">Agent only</option>
              {workflows.map((workflow) => (
                <option key={workflow.id} value={workflow.id}>
                  {workflow.name}{workflow.published_version_number ? ` · published v${workflow.published_version_number}` : ' · draft'}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Provider
            <select className="input mt-1" value={form.provider} onChange={(event) => setForm((current) => ({ ...current, provider: event.target.value }))}>
              <option value="">Auto-resolve</option>
              {(providers.length ? providers : [{ name: 'sandbox', label: 'Sandbox' }, { name: 'twilio', label: 'Twilio' }]).map((provider) => (
                <option key={provider.name} value={provider.name}>{provider.label}</option>
              ))}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Caller ID / from number
            <input className="input mt-1" placeholder="+91..." value={form.from_number} onChange={(event) => setForm((current) => ({ ...current, from_number: event.target.value }))} />
          </label>
          {formError && <p role="alert" className="text-xs font-semibold text-rose-700 sm:col-span-2">{formError}</p>}
        </form>
      </Modal>
    </div>
  )
}
