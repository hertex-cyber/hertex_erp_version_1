import { useCallback, useEffect, useState } from 'react'
import { Check, RefreshCw } from 'lucide-react'
import { Badge, EmptyState, LoadingBlock, PageHeader, SectionCard } from '../components/ui'
import { api, apiErrorMessage } from '../lib/api'

function CountCard({ label, value }) {
  return (
    <div className="card p-5">
      <p className="text-[10px] font-bold uppercase tracking-wider text-muted">{label}</p>
      <p className="mt-1 text-lg font-bold text-ink">{value}</p>
    </div>
  )
}

function RequestError({ children }) {
  return <p role="alert" className="text-sm text-rose-600">{children}</p>
}

export default function AiCallingOverview() {
  const [status, setStatus] = useState(null)
  const [health, setHealth] = useState(null)
  const [followUps, setFollowUps] = useState([])
  const [agents, setAgents] = useState([])
  const [workflows, setWorkflows] = useState([])
  const [contacts, setContacts] = useState([])
  const [campaigns, setCampaigns] = useState([])
  const [calls, setCalls] = useState([])
  const [assessments, setAssessments] = useState([])
  const [providers, setProviders] = useState([])
  const [voiceCredential, setVoiceCredential] = useState(null)
  const [geminiKey, setGeminiKey] = useState('')
  const [geminiNotice, setGeminiNotice] = useState('')
  const [errors, setErrors] = useState({})
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [updatingId, setUpdatingId] = useState('')
  const [saving, setSaving] = useState(false)
  const [contactForm, setContactForm] = useState({
    fullName: '',
    phone: '',
    consentEvidence: '',
    consentAt: '',
    hasConsent: false,
  })
  const [campaignForm, setCampaignForm] = useState({ name: '', agentId: '' })
  const [providerForm, setProviderForm] = useState({
    accountSid: '',
    authToken: '',
    fromNumber: '',
    voiceUrl: '',
    webhookBaseUrl: '',
  })
  const [selectedContactId, setSelectedContactId] = useState('')
  const [selectedCampaignId, setSelectedCampaignId] = useState('')
  const [selectedAgentId, setSelectedAgentId] = useState('')
  const [selectedCall, setSelectedCall] = useState(null)
  const [callReview, setCallReview] = useState(null)
  const [agentForm, setAgentForm] = useState({
    name: '',
    businessName: '',
    disclosure: '',
    objective: '',
    systemPrompt: '',
    voice: 'default',
  })
  const [workflowForm, setWorkflowForm] = useState({
    name: '',
    introduction: '',
    firstQuestion: '',
  })

  const refresh = useCallback(async () => {
    setRefreshing(true)
    const [
      statusResult,
      healthResult,
      followUpsResult,
      agentsResult,
      workflowsResult,
      contactsResult,
      campaignsResult,
      callsResult,
      assessmentsResult,
      providersResult,
      voiceResult,
    ] = await Promise.allSettled([
      api.get('/ai-calling/status'),
      api.get('/ai-calling/integrations/crm/health'),
      api.get('/ai-calling/integrations/crm/follow-ups', { params: { limit: 50 } }),
      api.get('/ai-calling/agents'),
      api.get('/ai-calling/workflows'),
      api.get('/ai-calling/contacts', { params: { limit: 200 } }),
      api.get('/ai-calling/campaigns', { params: { limit: 200 } }),
      api.get('/ai-calling/calls', { params: { limit: 200 } }),
      api.get('/ai-calling/assessments', { params: { limit: 200 } }),
      api.get('/ai-calling/providers'),
      api.get('/ai-calling/voice-credentials'),
    ])
    const nextErrors = {}
    if (statusResult.status === 'fulfilled') setStatus(statusResult.value.data)
    else nextErrors.status = apiErrorMessage(statusResult.reason)
    if (healthResult.status === 'fulfilled') setHealth(healthResult.value.data)
    else nextErrors.health = apiErrorMessage(healthResult.reason)
    if (followUpsResult.status === 'fulfilled') setFollowUps(followUpsResult.value.data)
    else nextErrors.followUps = apiErrorMessage(followUpsResult.reason)
    if (agentsResult.status === 'fulfilled') setAgents(agentsResult.value.data)
    else nextErrors.agents = apiErrorMessage(agentsResult.reason)
    if (workflowsResult.status === 'fulfilled') setWorkflows(workflowsResult.value.data)
    else nextErrors.workflows = apiErrorMessage(workflowsResult.reason)
    if (contactsResult.status === 'fulfilled') setContacts(contactsResult.value.data)
    else nextErrors.contacts = apiErrorMessage(contactsResult.reason)
    if (campaignsResult.status === 'fulfilled') setCampaigns(campaignsResult.value.data)
    else nextErrors.campaigns = apiErrorMessage(campaignsResult.reason)
    if (callsResult.status === 'fulfilled') setCalls(callsResult.value.data)
    else nextErrors.calls = apiErrorMessage(callsResult.reason)
    if (assessmentsResult.status === 'fulfilled') setAssessments(assessmentsResult.value.data)
    else nextErrors.assessments = apiErrorMessage(assessmentsResult.reason)
    if (providersResult.status === 'fulfilled') setProviders(providersResult.value.data)
    else nextErrors.providers = apiErrorMessage(providersResult.reason)
    if (voiceResult.status === 'fulfilled') setVoiceCredential(voiceResult.value.data)
    else nextErrors.gemini = apiErrorMessage(voiceResult.reason)
    if (providersResult.status === 'fulfilled') {
      const savedConfig = providersResult.value.data.find((item) => item.name === 'twilio')?.connection?.config || {}
      setProviderForm((current) => ({
        ...current,
        fromNumber: current.fromNumber || savedConfig.from_number || '',
        voiceUrl: current.voiceUrl || savedConfig.voice_url || '',
        webhookBaseUrl: current.webhookBaseUrl || savedConfig.webhook_base_url || '',
      }))
    }
    setErrors(nextErrors)
    setLoading(false)
    setRefreshing(false)
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const completeFollowUp = async (item) => {
    setUpdatingId(item.id)
    try {
      await api.patch(`/ai-calling/integrations/crm/follow-ups/${item.id}`, {
        status: 'completed',
      })
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, action: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const createAgent = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      await api.post('/ai-calling/agents', {
        name: agentForm.name,
        config: {
          business_name: agentForm.businessName,
          identity_disclosure: agentForm.disclosure,
          calling_objective: agentForm.objective,
          system_instructions: agentForm.systemPrompt || agentForm.objective,
          voice: agentForm.voice,
          compliance: { consent_required: true },
        },
      })
      setAgentForm({
        name: '',
        businessName: '',
        disclosure: '',
        objective: '',
        systemPrompt: '',
        voice: 'default',
      })
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, agents: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const publishAgent = async (agent) => {
    setUpdatingId(agent.id)
    try {
      await api.post(`/ai-calling/agents/${agent.id}/publish`, {})
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, agents: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const createWorkflow = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      await api.post('/ai-calling/workflows', {
        name: workflowForm.name,
        config: {
          start_step: 'introduction',
          steps: [
            {
              key: 'introduction',
              type: 'message',
              text: workflowForm.introduction,
              next_step: 'qualification',
            },
            {
              key: 'qualification',
              type: 'question',
              text: workflowForm.firstQuestion,
              next_step: 'complete',
            },
            { key: 'complete', type: 'end', text: 'Thank you for your time.' },
          ],
        },
      })
      setWorkflowForm({ name: '', introduction: '', firstQuestion: '' })
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, workflows: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const publishWorkflow = async (workflow) => {
    setUpdatingId(workflow.id)
    try {
      await api.post(`/ai-calling/workflows/${workflow.id}/publish`, {})
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, workflows: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const createContact = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      await api.post('/ai-calling/contacts', {
        full_name: contactForm.fullName,
        phone: contactForm.phone,
        consent_status: contactForm.hasConsent ? 'consented' : 'unknown',
        consent_source: contactForm.hasConsent ? contactForm.consentEvidence : null,
        consent_at: contactForm.hasConsent ? new Date(contactForm.consentAt).toISOString() : null,
      })
      setContactForm({ fullName: '', phone: '', consentEvidence: '', consentAt: '', hasConsent: false })
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, contacts: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const createCampaign = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      const response = await api.post('/ai-calling/campaigns', {
        name: campaignForm.name,
        agent_id: campaignForm.agentId,
        provider: 'twilio',
      })
      setCampaignForm({ name: '', agentId: '' })
      setSelectedCampaignId(response.data.id)
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, campaigns: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const addCampaignRecipient = async () => {
    if (!selectedCampaignId || !selectedContactId) return
    setUpdatingId(selectedCampaignId)
    try {
      const response = await api.post(`/ai-calling/campaigns/${selectedCampaignId}/recipients`, {
        contact_ids: [selectedContactId],
        recipients: [],
      })
      if (response.data.skipped_consent || response.data.skipped_suppressed) {
        setErrors((current) => ({
          ...current,
          campaignAction: `Recipient skipped: ${response.data.skipped_consent} without consent, ${response.data.skipped_suppressed} suppressed.`,
        }))
      } else {
        setErrors((current) => ({ ...current, campaignAction: '' }))
      }
      setSelectedContactId('')
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, campaignAction: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const runCampaign = async (campaign) => {
    if (!window.confirm(`Schedule campaign "${campaign.name}" to call its eligible recipients?`)) return
    setUpdatingId(campaign.id)
    try {
      await api.post(`/ai-calling/campaigns/${campaign.id}/schedule`, {
        scheduled_start_at: new Date(Date.now() + 60_000).toISOString(),
      })
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, campaignAction: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const updateCampaignStatus = async (campaign, action) => {
    setUpdatingId(campaign.id)
    try {
      await api.post(`/ai-calling/campaigns/${campaign.id}/${action}`, {})
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, campaignAction: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const saveProvider = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      const current = providers.find((item) => item.name === 'twilio')?.connection
      const credentials = providerForm.accountSid && providerForm.authToken
        ? { account_sid: providerForm.accountSid, auth_token: providerForm.authToken }
        : undefined
      if (!current && !credentials) {
        throw new Error('Enter both Twilio credentials when creating the connection.')
      }
      await api.put('/ai-calling/providers/twilio/connection', {
        name: 'Twilio Programmable Voice',
        config: {
          from_number: providerForm.fromNumber,
          voice_url: providerForm.voiceUrl,
          webhook_base_url: providerForm.webhookBaseUrl,
        },
        ...(credentials ? { credentials } : {}),
      })
      setProviderForm((currentForm) => ({ ...currentForm, accountSid: '', authToken: '' }))
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, providers: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const validateProvider = async () => {
    setUpdatingId('twilio')
    try {
      await api.post('/ai-calling/providers/twilio/validate', {})
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, providers: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const saveGeminiKey = async (event) => {
    event.preventDefault()
    if (!geminiKey.trim()) return
    setSaving(true)
    setGeminiNotice('')
    try {
      await api.put('/ai-calling/voice-credentials', { api_key: geminiKey.trim() })
      setGeminiKey('')
      setErrors((current) => ({ ...current, gemini: '' }))
      setGeminiNotice('Gemini Live key saved for this workspace.')
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, gemini: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const validateGeminiKey = async () => {
    setUpdatingId('gemini')
    setGeminiNotice('')
    try {
      await api.post('/ai-calling/voice-credentials/validate', {})
      setErrors((current) => ({ ...current, gemini: '' }))
      setGeminiNotice('Gemini Live connection verified.')
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, gemini: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const queueCall = async (event) => {
    event.preventDefault()
    if (!selectedContactId || !selectedAgentId) return
    setSaving(true)
    try {
      const contact = contacts.find((item) => item.id === selectedContactId)
      await api.post('/ai-calling/calls', {
        agent_id: selectedAgentId,
        contact_id: selectedContactId,
        destination_phone: contact.phone,
        provider: 'twilio',
      })
      setErrors((current) => ({ ...current, calls: '' }))
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, calls: apiErrorMessage(error) }))
    } finally {
      setSaving(false)
    }
  }

  const loadCallDetails = async (call) => {
    setSelectedCall(call)
    setCallReview(null)
    const [transcript, assessment] = await Promise.allSettled([
      api.get(`/ai-calling/calls/${call.id}/transcript`),
      api.get(`/ai-calling/calls/${call.id}/assessment`),
    ])
    setCallReview({
      transcript: transcript.status === 'fulfilled' ? transcript.value.data : null,
      transcriptError: transcript.status === 'rejected' ? apiErrorMessage(transcript.reason) : '',
      assessment: assessment.status === 'fulfilled' ? assessment.value.data : null,
      assessmentError: assessment.status === 'rejected' ? apiErrorMessage(assessment.reason) : '',
    })
  }

  const reviewAssessment = async (assessment, decision) => {
    const notes = decision === 'rejected'
      ? window.prompt('Reason for rejecting this assessment (required):') || ''
      : ''
    if (decision === 'rejected' && notes.trim().length < 3) return
    setUpdatingId(assessment.call_id)
    try {
      await api.post(`/ai-calling/calls/${assessment.call_id}/assessment/review`, {
        decision,
        notes,
      })
      if (selectedCall) await loadCallDetails(selectedCall)
      await refresh()
    } catch (error) {
      setErrors((current) => ({ ...current, assessments: apiErrorMessage(error) }))
    } finally {
      setUpdatingId('')
    }
  }

  const openFollowUps = followUps.filter((item) => ['open', 'in_progress'].includes(item.status))
  const activeTwilio = providers.find((item) => item.name === 'twilio')?.connection
  const completedCalls = calls.filter((call) => call.status === 'completed')
  const totalCallMinutes = completedCalls.reduce((sum, call) => sum + (call.duration_seconds || 0), 0) / 60

  return (
    <div data-testid="ai-calling-overview">
      <PageHeader
        eyebrow="AI Calling"
        title="AI Calling"
        description="Monitor voice-agent operations, CRM integration health, and sales follow-ups."
        actions={(
          <button type="button" className="btn-secondary" onClick={() => void refresh()} disabled={refreshing}>
            <RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} />
            Refresh
          </button>
        )}
      />
      {loading && <LoadingBlock label="Loading AI Calling status…" />}
      {errors.status && <RequestError>{errors.status}</RequestError>}
      {status && (
        <div className="mb-5 grid gap-4 md:grid-cols-4">
          <CountCard label="Module" value={status.enabled ? 'Enabled' : 'Disabled'} />
          <CountCard label="Mode" value={status.mode === 'crm_integrated' ? 'CRM integrated' : 'Standalone'} />
          <CountCard label="CRM connector" value={status.crm_integration_enabled ? 'Enabled' : 'Disabled'} />
          <CountCard label="Live calling" value={status.live_calling_enabled ? 'Enabled' : 'Held by operator' } />
        </div>
      )}
      {status && !status.live_calling_enabled && (
        <div role="status" className="mb-5 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
          Live provider calls are held by deployment safeguards; no live carrier calls will be dispatched.
          {status.live_calling_blockers?.map((blocker) => <p key={blocker} className="mt-1">{blocker}.</p>)}
        </div>
      )}
      {errors.health && <RequestError>{errors.health}</RequestError>}
      {health && (
        <SectionCard
          title="CRM integration health"
          description="Queue status and failed CRM synchronization events for this workspace."
          className="mb-5"
          bodyClassName="p-5"
        >
          <div className="mb-4 flex flex-wrap items-center gap-3">
            <Badge tone={health.status === 'healthy' ? 'positive' : health.status === 'disabled' ? 'neutral' : 'warning'}>
              {health.status}
            </Badge>
            <span className="text-xs text-muted">
              Auto-dial {health.auto_dial_enabled ? 'enabled' : 'disabled'}
            </span>
            <span className="text-xs text-muted">
              {health.link_count} CRM links
            </span>
          </div>
          {health.status === 'misconfigured' && (
            <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              CRM calling is not ready. Check the selected agent and the failed events below.
            </div>
          )}
          {health.recent_failures?.length > 0 && (
            <ul className="space-y-2">
              {health.recent_failures.slice(0, 5).map((failure) => (
                <li key={`${failure.id}-${failure.last_error}`} className="rounded-xl bg-surface-2 p-3 text-xs">
                  <span className="font-semibold text-ink">{failure.event_type}</span>
                  <span className="ml-2 text-rose-700">{failure.last_error}</span>
                </li>
              ))}
            </ul>
          )}
          {!health.recent_failures?.length && (
            <p className="text-sm text-muted">No recent failed CRM events.</p>
          )}
        </SectionCard>
      )}
      <div className="my-5 grid gap-5 xl:grid-cols-2">
        <SectionCard
          title="AI agent builder"
          description="Create a draft agent with identity disclosure and an explicit call objective."
          bodyClassName="p-5"
        >
          {errors.agents && <RequestError>{errors.agents}</RequestError>}
          <form className="mb-5 grid gap-3 sm:grid-cols-2" onSubmit={createAgent}>
            <label className="text-xs font-semibold text-ink-soft">
              Agent name
              <input
                className="input mt-1"
                required
                maxLength={160}
                value={agentForm.name}
                onChange={(event) => setAgentForm((current) => ({ ...current, name: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Business name
              <input
                className="input mt-1"
                required
                value={agentForm.businessName}
                onChange={(event) => setAgentForm((current) => ({ ...current, businessName: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              AI identity disclosure
              <input
                className="input mt-1"
                required
                value={agentForm.disclosure}
                onChange={(event) => setAgentForm((current) => ({ ...current, disclosure: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Calling objective
              <textarea
                className="input mt-1 min-h-20"
                required
                value={agentForm.objective}
                onChange={(event) => setAgentForm((current) => ({ ...current, objective: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              System prompt (Gemini instructions)
              <textarea
                className="input mt-1 min-h-28"
                placeholder="Instructions for how the voice agent should speak, qualify, and handle objections."
                value={agentForm.systemPrompt}
                onChange={(event) => setAgentForm((current) => ({ ...current, systemPrompt: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Gemini voice
              <select
                className="input mt-1"
                value={agentForm.voice}
                onChange={(event) => setAgentForm((current) => ({ ...current, voice: event.target.value }))}
              >
                <option value="default">Model default</option>
                <option value="Kore">Kore</option>
                <option value="Puck">Puck</option>
                <option value="Charon">Charon</option>
                <option value="Fenrir">Fenrir</option>
                <option value="Aoede">Aoede</option>
                <option value="Leda">Leda</option>
                <option value="Orus">Orus</option>
                <option value="Zephyr">Zephyr</option>
              </select>
            </label>
            <button type="submit" className="btn-primary self-end" disabled={saving}>
              Save agent draft
            </button>
          </form>
          <div className="space-y-2">
            {agents.map((agent) => (
              <div key={agent.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-surface-2 p-3">
                <div>
                  <p className="text-sm font-semibold text-ink">{agent.name}</p>
                  <p className="text-xs text-muted">
                    v{agent.latest_version_number} · {agent.status}
                  </p>
                </div>
                {agent.draft_version_number && (
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={updatingId === agent.id}
                    onClick={() => void publishAgent(agent)}
                  >
                    Publish draft
                  </button>
                )}
              </div>
            ))}
            {agents.length === 0 && <p className="text-sm text-muted">No agents configured yet.</p>}
          </div>
        </SectionCard>

        <SectionCard
          title="Workflow builder"
          description="Create a configurable introduction, qualification question, and completion path."
          bodyClassName="p-5"
        >
          {errors.workflows && <RequestError>{errors.workflows}</RequestError>}
          <form className="mb-5 grid gap-3" onSubmit={createWorkflow}>
            <label className="text-xs font-semibold text-ink-soft">
              Workflow name
              <input
                className="input mt-1"
                required
                maxLength={160}
                value={workflowForm.name}
                onChange={(event) => setWorkflowForm((current) => ({ ...current, name: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Introduction
              <textarea
                className="input mt-1 min-h-16"
                required
                value={workflowForm.introduction}
                onChange={(event) => setWorkflowForm((current) => ({ ...current, introduction: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              First qualification question
              <textarea
                className="input mt-1 min-h-16"
                required
                value={workflowForm.firstQuestion}
                onChange={(event) => setWorkflowForm((current) => ({ ...current, firstQuestion: event.target.value }))}
              />
            </label>
            <button type="submit" className="btn-primary" disabled={saving}>
              Save workflow draft
            </button>
          </form>
          <div className="space-y-2">
            {workflows.map((workflow) => (
              <div key={workflow.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-surface-2 p-3">
                <div>
                  <p className="text-sm font-semibold text-ink">{workflow.name}</p>
                  <p className="text-xs text-muted">
                    v{workflow.latest_version_number} · {workflow.status}
                  </p>
                </div>
                {workflow.draft_version_number && (
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={updatingId === workflow.id}
                    onClick={() => void publishWorkflow(workflow)}
                  >
                    Publish draft
                  </button>
                )}
              </div>
            ))}
            {workflows.length === 0 && <p className="text-sm text-muted">No workflows configured yet.</p>}
          </div>
        </SectionCard>
      </div>
      {errors.followUps && <RequestError>{errors.followUps}</RequestError>}
      {errors.action && <RequestError>{errors.action}</RequestError>}
      <SectionCard
        title="Open call follow-ups"
        description="CRM-owned callback and sales tasks created from assessed calls."
        bodyClassName="overflow-x-auto"
      >
        {openFollowUps.length === 0 ? (
          <EmptyState
            compact
            title="No open call follow-ups"
            description="New tasks will appear here after CRM applies a call-assessment policy."
          />
        ) : (
          <table className="min-w-full divide-y divide-line text-left text-sm">
            <thead className="bg-surface-2 text-[10px] font-bold uppercase tracking-wider text-muted">
              <tr>
                <th className="px-5 py-3">Task</th>
                <th className="px-5 py-3">Due</th>
                <th className="px-5 py-3">Priority</th>
                <th className="px-5 py-3">Status</th>
                <th className="px-5 py-3"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {openFollowUps.map((item) => (
                <tr key={item.id}>
                  <td className="px-5 py-3">
                    <p className="font-semibold text-ink">{item.subject}</p>
                    <p className="text-xs text-muted">{item.task_type}</p>
                  </td>
                  <td className="whitespace-nowrap px-5 py-3 text-xs text-ink-soft">
                    {item.callback_at
                      ? new Date(item.callback_at).toLocaleString()
                      : new Date(item.due_at).toLocaleString()}
                  </td>
                  <td className="px-5 py-3"><Badge>{item.priority}</Badge></td>
                  <td className="px-5 py-3"><Badge>{item.status}</Badge></td>
                  <td className="px-5 py-3 text-right">
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={updatingId === item.id}
                      onClick={() => void completeFollowUp(item)}
                    >
                      <Check size={14} />
                      Complete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </SectionCard>
      <SectionCard
        title="Gemini Live voice provider"
        description="Tenant-scoped Gemini API key used for AI voice sessions. Keys are encrypted and never returned in full."
        className="mb-5"
        bodyClassName="p-5"
      >
        {errors.gemini && <RequestError>{errors.gemini}</RequestError>}
        {geminiNotice && <p role="status" className="mb-3 text-xs font-semibold text-emerald-700">{geminiNotice}</p>}
        {voiceCredential && (
          <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl bg-surface-2 p-3 text-xs">
            <Badge tone={voiceCredential.configured ? 'positive' : 'warning'}>
              {voiceCredential.configured ? 'Configured' : 'Not configured'}
            </Badge>
            <span className="text-muted">
              Source: {voiceCredential.source === 'tenant' ? 'Workspace key' : voiceCredential.source === 'environment' ? 'Platform env fallback' : 'None'}
            </span>
            {voiceCredential.mask && <span className="font-mono text-ink-soft">{voiceCredential.mask}</span>}
            <span className="text-muted">Model: {voiceCredential.model}</span>
            {!voiceCredential.runtime_ready && voiceCredential.blockers?.length > 0 && (
              <span className="w-full text-amber-800">{voiceCredential.blockers.join('. ')}</span>
            )}
          </div>
        )}
        <form className="flex flex-wrap items-end gap-3" onSubmit={saveGeminiKey}>
          <label className="min-w-64 flex-1 text-xs font-semibold text-ink-soft">
            {voiceCredential?.tenant_credential_configured ? 'Replace Gemini API key' : 'Gemini API key'}
            <input
              className="input mt-1"
              type="password"
              autoComplete="new-password"
              placeholder="Enter Gemini API key"
              value={geminiKey}
              onChange={(event) => setGeminiKey(event.target.value)}
            />
          </label>
          <button type="submit" className="btn-primary" disabled={saving || !geminiKey.trim()}>
            Save Gemini key
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={!voiceCredential?.configured || updatingId === 'gemini'}
            onClick={() => void validateGeminiKey()}
          >
            Validate Gemini
          </button>
        </form>
      </SectionCard>
      <div className="my-5 grid gap-5 xl:grid-cols-2">
        <SectionCard
          title="Twilio connection"
          description="Credentials are write-only and encrypted by the backend. Never paste secrets into support messages."
          bodyClassName="p-5"
        >
          {errors.providers && <RequestError>{errors.providers}</RequestError>}
          <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
            The approved conversational runtime URL is required. AI speech processing is not enabled until its vendor and privacy review are approved. Inbound AI call handling is not implemented yet; do not point a live Twilio number at this ERP for inbound calls.
          </div>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveProvider}>
            <label className="text-xs font-semibold text-ink-soft">
              Twilio Account SID
              <input
                className="input mt-1"
                autoComplete="off"
                required={!activeTwilio?.credentials_configured}
                value={providerForm.accountSid}
                onChange={(event) => setProviderForm((current) => ({ ...current, accountSid: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Twilio Auth Token
              <input
                className="input mt-1"
                type="password"
                autoComplete="new-password"
                required={!activeTwilio?.credentials_configured}
                value={providerForm.authToken}
                onChange={(event) => setProviderForm((current) => ({ ...current, authToken: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Twilio caller ID / number
              <input
                className="input mt-1"
                required
                placeholder="+91..."
                value={providerForm.fromNumber}
                onChange={(event) => setProviderForm((current) => ({ ...current, fromNumber: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Approved TwiML voice runtime URL
              <input
                className="input mt-1"
                type="url"
                required
                placeholder="https://..."
                value={providerForm.voiceUrl}
                onChange={(event) => setProviderForm((current) => ({ ...current, voiceUrl: event.target.value }))}
              />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Public HTTPS ERP base URL (Twilio status callbacks)
              <input
                className="input mt-1"
                type="url"
                required
                placeholder="https://erp.example.com"
                value={providerForm.webhookBaseUrl}
                onChange={(event) => setProviderForm((current) => ({ ...current, webhookBaseUrl: event.target.value }))}
              />
            </label>
            <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
              <button type="submit" className="btn-primary" disabled={saving}>Save encrypted connection</button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!activeTwilio?.credentials_configured || updatingId === 'twilio'}
                onClick={() => void validateProvider()}
              >
                Validate Twilio account
              </button>
              {activeTwilio && <Badge tone={activeTwilio.status === 'active' ? 'positive' : 'warning'}>{activeTwilio.status}</Badge>}
            </div>
          </form>
          {activeTwilio?.credentials_hint && (
            <p className="mt-3 text-xs text-muted">Saved credential hint: {activeTwilio.credentials_hint}. Secret values are never returned.</p>
          )}
        </SectionCard>

        <SectionCard
          title="Contacts and consent"
          description="Only contacts with documented consent can be selected for outbound calls."
          bodyClassName="p-5"
        >
          {errors.contacts && <RequestError>{errors.contacts}</RequestError>}
          <form className="mb-5 grid gap-3 sm:grid-cols-2" onSubmit={createContact}>
            <label className="text-xs font-semibold text-ink-soft">
              Contact name
              <input className="input mt-1" required maxLength={160} value={contactForm.fullName} onChange={(event) => setContactForm((current) => ({ ...current, fullName: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Phone (E.164)
              <input className="input mt-1" required pattern="^\+?[1-9]\d{6,14}$" placeholder="+91..." value={contactForm.phone} onChange={(event) => setContactForm((current) => ({ ...current, phone: event.target.value }))} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft sm:col-span-2">
              <input type="checkbox" checked={contactForm.hasConsent} onChange={(event) => setContactForm((current) => ({ ...current, hasConsent: event.target.checked }))} />
              I have verified that consent for automated voice calls was recorded.
            </label>
            {contactForm.hasConsent && (
              <>
                <label className="text-xs font-semibold text-ink-soft">
                  Consent evidence/source reference
                  <input className="input mt-1" required maxLength={120} value={contactForm.consentEvidence} onChange={(event) => setContactForm((current) => ({ ...current, consentEvidence: event.target.value }))} />
                </label>
                <label className="text-xs font-semibold text-ink-soft">
                  Consent captured at
                  <input className="input mt-1" type="datetime-local" required value={contactForm.consentAt} onChange={(event) => setContactForm((current) => ({ ...current, consentAt: event.target.value }))} />
                </label>
              </>
            )}
            <button type="submit" className="btn-primary sm:col-span-2" disabled={saving}>Add contact</button>
          </form>
          <div className="max-h-64 space-y-2 overflow-auto">
            {contacts.map((contact) => (
              <div key={contact.id} className="flex items-center justify-between gap-3 rounded-xl bg-surface-2 p-3 text-xs">
                <span className="font-semibold text-ink">{contact.full_name || 'Unnamed'} · {contact.phone}</span>
                <Badge tone={contact.consent_status === 'consented' && contact.consent_at && contact.consent_source ? 'positive' : 'warning'}>{contact.consent_status}</Badge>
              </div>
            ))}
            {!contacts.length && <p className="text-sm text-muted">No contacts yet.</p>}
          </div>
        </SectionCard>
      </div>

      <SectionCard
        title="Campaign operations"
        description="Build a campaign, add consented contacts, then explicitly schedule it. Backend consent and suppression checks still apply."
        className="mb-5"
        bodyClassName="p-5"
      >
        {errors.campaigns && <RequestError>{errors.campaigns}</RequestError>}
        {errors.campaignAction && <RequestError>{errors.campaignAction}</RequestError>}
        <form className="mb-4 grid gap-3 md:grid-cols-[1fr_1fr_auto]" onSubmit={createCampaign}>
          <input className="input" required maxLength={160} placeholder="Campaign name" value={campaignForm.name} onChange={(event) => setCampaignForm((current) => ({ ...current, name: event.target.value }))} />
          <select className="input" required value={campaignForm.agentId} onChange={(event) => setCampaignForm((current) => ({ ...current, agentId: event.target.value }))}>
            <option value="">Select a published agent</option>
            {agents.filter((agent) => agent.published_version_number).map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
          </select>
          <button type="submit" className="btn-primary" disabled={saving}>Create draft</button>
        </form>
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <select className="input max-w-sm" value={selectedCampaignId} onChange={(event) => setSelectedCampaignId(event.target.value)}>
            <option value="">Select campaign to add recipient</option>
            {campaigns.filter((campaign) => campaign.status === 'draft').map((campaign) => <option key={campaign.id} value={campaign.id}>{campaign.name}</option>)}
          </select>
          <select className="input max-w-sm" value={selectedContactId} onChange={(event) => setSelectedContactId(event.target.value)}>
            <option value="">Select consented contact</option>
            {contacts.filter((contact) => contact.status === 'active' && contact.consent_status === 'consented' && contact.consent_at && contact.consent_source).map((contact) => <option key={contact.id} value={contact.id}>{contact.full_name} · {contact.phone}</option>)}
          </select>
          <button type="button" className="btn-secondary" disabled={!selectedCampaignId || !selectedContactId || Boolean(updatingId)} onClick={() => void addCampaignRecipient()}>Add recipient</button>
        </div>
        <div className="space-y-2">
          {campaigns.map((campaign) => (
            <div key={campaign.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-surface-2 p-3">
              <div>
                <p className="text-sm font-semibold text-ink">{campaign.name}</p>
                <p className="text-xs text-muted">{campaign.status} · Agent {agents.find((agent) => agent.id === campaign.agent_id)?.name || campaign.agent_id}</p>
              </div>
              <div className="flex gap-2">
                {campaign.status === 'draft' && (
                  <button type="button" className="btn-secondary" disabled={!status?.live_calling_enabled || updatingId === campaign.id} onClick={() => void runCampaign(campaign)}>Schedule calls</button>
                )}
                {campaign.status === 'scheduled' && (
                  <button type="button" className="btn-secondary" disabled={updatingId === campaign.id} onClick={() => void updateCampaignStatus(campaign, 'pause')}>Pause</button>
                )}
                {campaign.status === 'paused' && (
                  <button type="button" className="btn-secondary" disabled={!status?.live_calling_enabled || updatingId === campaign.id} onClick={() => void updateCampaignStatus(campaign, 'resume')}>Resume</button>
                )}
                <Badge>{campaign.status}</Badge>
              </div>
            </div>
          ))}
          {!campaigns.length && <p className="text-sm text-muted">No campaigns created yet.</p>}
        </div>
      </SectionCard>

      <div className="mb-5 grid gap-4 md:grid-cols-4">
        <CountCard label="Total calls" value={calls.length} />
        <CountCard label="Completed calls" value={completedCalls.length} />
        <CountCard label="Call minutes" value={totalCallMinutes.toFixed(1)} />
        <CountCard label="Assessments awaiting review" value={assessments.filter((item) => item.requires_human_review && !item.review_decision).length} />
      </div>
      <p className="mb-5 text-xs text-muted">Usage is based on recorded call duration. Provider charges and customer-billable amounts are not estimated until approved rate cards and reconciliation are implemented.</p>

      <div className="grid gap-5 xl:grid-cols-2">
        <SectionCard
          title="Call history and transcript review"
          description="Tenant-scoped call records, transcript access, and provider error details."
          bodyClassName="overflow-x-auto"
        >
          {errors.calls && <RequestError>{errors.calls}</RequestError>}
          <form className="mb-4 flex flex-wrap gap-2 p-4" onSubmit={queueCall}>
            <select className="input min-w-48 flex-1" required value={selectedAgentId} onChange={(event) => setSelectedAgentId(event.target.value)}>
              <option value="">Select published agent</option>
              {agents.filter((agent) => agent.published_version_number).map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
            </select>
            <select className="input min-w-48 flex-1" required value={selectedContactId} onChange={(event) => setSelectedContactId(event.target.value)}>
              <option value="">Select consented contact</option>
              {contacts.filter((contact) => contact.status === 'active' && contact.consent_status === 'consented' && contact.consent_at && contact.consent_source).map((contact) => <option key={contact.id} value={contact.id}>{contact.full_name} · {contact.phone}</option>)}
            </select>
            <button type="submit" className="btn-primary" disabled={saving || !activeTwilio?.credentials_configured || !status?.live_calling_enabled}>Queue call</button>
          </form>
          <div className="max-h-[28rem] divide-y divide-line overflow-auto">
            {calls.map((call) => (
              <div key={call.id} className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
                <div>
                  <p className="font-semibold text-ink">{call.to_number} · {call.direction}</p>
                  <p className="text-xs text-muted">{call.created_at ? new Date(call.created_at).toLocaleString() : ''} · {call.duration_seconds || 0}s</p>
                  {call.error_message && <p className="text-xs text-rose-700">{call.error_message}</p>}
                </div>
                <div className="flex items-center gap-2">
                  <Badge tone={call.status === 'completed' ? 'positive' : call.error_code ? 'warning' : 'neutral'}>{call.status}</Badge>
                  <button type="button" className="btn-secondary" onClick={() => void loadCallDetails(call)}>Review</button>
                </div>
              </div>
            ))}
            {!calls.length && <EmptyState compact title="No calls yet" description="Queued and completed calls appear here." />}
          </div>
        </SectionCard>

        <SectionCard
          title="Assessment review"
          description="Human review actions preserve the reviewer's decision in the audit trail."
          bodyClassName="overflow-x-auto"
        >
          {errors.assessments && <RequestError>{errors.assessments}</RequestError>}
          <div className="max-h-[28rem] divide-y divide-line overflow-auto">
            {assessments.map((assessment) => (
              <div key={assessment.id} className="space-y-2 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-semibold text-ink">{assessment.outcome || assessment.status} · Score {assessment.qualification_score ?? '—'}</p>
                  <Badge tone={assessment.requires_human_review && !assessment.review_decision ? 'warning' : 'neutral'}>{assessment.review_decision || assessment.status}</Badge>
                </div>
                <p className="text-xs text-ink-soft">{assessment.summary || 'No summary available.'}</p>
                {assessment.requires_human_review && !assessment.review_decision && (
                  <div className="flex gap-2">
                    <button type="button" className="btn-secondary" disabled={updatingId === assessment.call_id} onClick={() => void reviewAssessment(assessment, 'approved')}>Approve</button>
                    <button type="button" className="btn-secondary" disabled={updatingId === assessment.call_id} onClick={() => void reviewAssessment(assessment, 'rejected')}>Reject</button>
                  </div>
                )}
              </div>
            ))}
            {!assessments.length && <EmptyState compact title="No assessments" description="AI assessments and review decisions appear here." />}
          </div>
        </SectionCard>
      </div>
      {selectedCall && (
        <SectionCard
          title={`Call review · ${selectedCall.to_number}`}
          description="Transcript and linked assessment."
          className="mt-5"
          bodyClassName="grid gap-5 p-5 md:grid-cols-2"
        >
          <div>
            <h3 className="mb-2 text-sm font-semibold text-ink">Transcript</h3>
            {callReview?.transcriptError ? <p className="text-sm text-muted">{callReview.transcriptError}</p> : (
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-xl bg-surface-2 p-3 text-xs">{callReview?.transcript?.full_text || 'No transcript recorded.'}</pre>
            )}
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-ink">Assessment</h3>
            {callReview?.assessmentError ? <p className="text-sm text-muted">{callReview.assessmentError}</p> : (
              <div className="rounded-xl bg-surface-2 p-3 text-sm">
                <p className="font-semibold">{callReview?.assessment?.outcome || 'No assessment'}</p>
                <p className="mt-2 text-xs">{callReview?.assessment?.summary || ''}</p>
                {callReview?.assessment?.callback_at && <p className="mt-2 text-xs">Callback: {new Date(callReview.assessment.callback_at).toLocaleString()}</p>}
              </div>
            )}
          </div>
        </SectionCard>
      )}
    </div>
  )
}
