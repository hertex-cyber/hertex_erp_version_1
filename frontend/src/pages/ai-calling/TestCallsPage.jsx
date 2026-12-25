import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { PhoneCall } from 'lucide-react'
import { Badge, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { CallingPageHeader, Notice, RequestError } from './shared'

export default function TestCallsPage() {
  const [agents, setAgents] = useState([])
  const [contacts, setContacts] = useState([])
  const [providers, setProviders] = useState([])
  const [versions, setVersions] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [result, setResult] = useState(null)
  const [call, setCall] = useState(null)
  const [form, setForm] = useState({
    agent_id: '',
    version_number: '',
    contact_id: '',
    destination_phone: '',
    provider: 'sandbox',
    from_number: '',
  })

  const loadInitial = useCallback(async () => {
    try {
      const [agentResponse, contactResponse, providerResponse] = await Promise.all([
        api.get('/ai-calling/agents'),
        api.get('/ai-calling/contacts', { params: { consent_status: 'consented', limit: 500 } }),
        api.get('/ai-calling/providers').catch(() => ({ data: [] })),
      ])
      setAgents(agentResponse.data)
      setContacts(contactResponse.data)
      setProviders(providerResponse.data)
      const firstAgent = agentResponse.data.find((agent) => agent.published_version_number) || agentResponse.data[0]
      if (firstAgent) {
        setForm((current) => ({
          ...current,
          agent_id: firstAgent.id,
          version_number: String(firstAgent.published_version_number || firstAgent.draft_version_number || ''),
          provider: providerResponse.data.find((item) => item.name === 'sandbox')?.name || 'sandbox',
        }))
      }
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadInitial()
  }, [loadInitial])

  useEffect(() => {
    if (!form.agent_id) {
      setVersions([])
      return
    }
    let cancelled = false
    api.get(`/ai-calling/agents/${form.agent_id}/versions`)
      .then((response) => {
        if (!cancelled) setVersions(response.data)
      })
      .catch(() => {
        if (!cancelled) setVersions([])
      })
    return () => { cancelled = true }
  }, [form.agent_id])

  const selectedAgent = useMemo(() => agents.find((agent) => agent.id === form.agent_id), [agents, form.agent_id])
  const selectedVersion = useMemo(() => versions.find((version) => String(version.version_number) === String(form.version_number)), [form.version_number, versions])
  const selectedContact = useMemo(() => contacts.find((contact) => contact.id === form.contact_id), [contacts, form.contact_id])
  const validContacts = useMemo(() => contacts.filter((contact) => (
    contact.consent_status === 'consented' && contact.consent_at && String(contact.consent_source || '').trim()
  )), [contacts])

  const chooseContact = (contactId) => {
    const contact = contacts.find((item) => item.id === contactId)
    setForm((current) => ({
      ...current,
      contact_id: contactId,
      destination_phone: contact?.phone || current.destination_phone,
    }))
    setResult(null)
    setCall(null)
  }

  const runReadiness = async (event) => {
    event.preventDefault()
    setBusyKey('validate')
    setError('')
    setNotice('')
    setResult(null)
    setCall(null)
    try {
      const payload = {
        destination_phone: form.destination_phone.replace(/[\s\-()]/g, ''),
        dry_run: true,
      }
      if (form.version_number) payload.version_number = Number(form.version_number)
      const response = await api.post(`/ai-calling/agents/${form.agent_id}/test-call`, payload)
      setResult(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const dispatchTestCall = async () => {
    if (!window.confirm(`Dispatch a real ${form.provider || 'provider'} call to ${form.destination_phone}?`)) return
    setBusyKey('dispatch')
    setError('')
    setNotice('')
    try {
      const payload = {
        agent_id: form.agent_id,
        contact_id: form.contact_id,
        destination_phone: form.destination_phone.replace(/[\s\-()]/g, ''),
        provider: form.provider || null,
        from_number: form.from_number || null,
        version_number: Number(form.version_number),
        context: { test_call: true, source: 'ai_calling_test_center' },
      }
      const response = await api.post('/ai-calling/calls', payload)
      setCall(response.data)
      setNotice(`Test call created in status ${response.data.status}.`)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const canDispatch = Boolean(
    result
    && selectedVersion?.status === 'published'
    && form.contact_id
    && validContacts.some((contact) => contact.id === form.contact_id)
    && form.destination_phone
  )

  return (
    <div>
      <CallingPageHeader
        title="Test calls"
        description="Validate an agent version's readiness, then optionally dispatch a real test call to a consent-verified contact."
        onRefresh={loadInitial}
        refreshing={loading}
      />
      <Notice tone="info">
        Readiness checks are dry-run and do not place a call. Real test calls use the selected published version, provider connection, and the same consent and suppression safeguards as production dialing.
      </Notice>
      <RequestError>{error}</RequestError>
      <Notice tone="positive">{notice}</Notice>

      <div className="grid gap-5 xl:grid-cols-2">
        <form onSubmit={runReadiness}>
          <SectionCard title="Test call setup" description="Select an agent version, consent-verified contact, and destination." bodyClassName="grid gap-3 p-5 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Agent
              <select
                className="input mt-1"
                required
                value={form.agent_id}
                onChange={(event) => {
                  const agent = agents.find((item) => item.id === event.target.value)
                  setForm((current) => ({
                    ...current,
                    agent_id: event.target.value,
                    version_number: String(agent?.published_version_number || agent?.draft_version_number || ''),
                  }))
                  setResult(null)
                  setCall(null)
                }}
              >
                <option value="">Select agent</option>
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}{agent.published_version_number ? ` · published v${agent.published_version_number}` : ' · no published version'}
                  </option>
                ))}
              </select>
              {selectedAgent && !selectedAgent.published_version_number && <span className="mt-1 block text-[11px] font-normal text-amber-700">A published version is required for a real test call; readiness can still check the draft.</span>}
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Agent version
              <select className="input mt-1" value={form.version_number} onChange={(event) => { setForm((current) => ({ ...current, version_number: event.target.value })); setResult(null); setCall(null) }}>
                <option value="">Latest draft or published</option>
                {versions.map((version) => (
                  <option key={version.id} value={version.version_number}>v{version.version_number} · {version.status}</option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Consent-verified contact
              <select className="input mt-1" required value={form.contact_id} onChange={(event) => chooseContact(event.target.value)}>
                <option value="">Select contact</option>
                {validContacts.map((contact) => (
                  <option key={contact.id} value={contact.id}>{contact.full_name || 'Unnamed'} · {contact.phone}</option>
                ))}
              </select>
              {!validContacts.length && <span className="mt-1 block text-[11px] font-normal text-amber-700">No fully consented contacts. <Link to="/ai-calling/contacts" className="underline">Add consent evidence</Link> first.</span>}
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Destination phone
              <input className="input mt-1" required pattern="^\+?[1-9]\d{6,14}$" value={form.destination_phone} onChange={(event) => { setForm((current) => ({ ...current, destination_phone: event.target.value })); setResult(null); setCall(null) }} />
              {selectedContact && selectedContact.phone !== form.destination_phone.replace(/[\s\-()]/g, '') && <span className="mt-1 block text-[11px] font-normal text-rose-700">Destination must match the selected contact phone.</span>}
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Provider
              <select className="input mt-1" value={form.provider} onChange={(event) => setForm((current) => ({ ...current, provider: event.target.value }))}>
                <option value="">Auto-resolve</option>
                {(providers.length ? providers : [{ name: 'sandbox', label: 'Sandbox' }, { name: 'twilio', label: 'Twilio' }]).map((provider) => (
                  <option key={provider.name} value={provider.name}>{provider.label}{provider.connection?.status ? ` · ${provider.connection.status}` : ''}</option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              From number (optional)
              <input className="input mt-1" placeholder="+91..." value={form.from_number} onChange={(event) => setForm((current) => ({ ...current, from_number: event.target.value }))} />
            </label>
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <button type="submit" className="btn-primary" disabled={loading || busyKey === 'validate' || !form.agent_id || !form.destination_phone}>
                {busyKey === 'validate' ? 'Checking…' : 'Validate readiness'}
              </button>
              <button type="button" className="btn-secondary" disabled={!canDispatch || Boolean(busyKey)} onClick={() => void dispatchTestCall()}>
                <PhoneCall size={15} /> {busyKey === 'dispatch' ? 'Dispatching…' : 'Dispatch live test call'}
              </button>
            </div>
            {result && !canDispatch && (
              <p className="text-[11px] text-muted sm:col-span-2">Live dispatch needs a published selected version and a consented contact. {selectedVersion?.status !== 'published' ? 'Selected version is not published. ' : ''}You can publish it from the agent editor.</p>
            )}
          </SectionCard>
        </form>

        <div className="space-y-5">
          <SectionCard title="Readiness result" description="Returned configuration summary for the selected version." bodyClassName="p-5">
            {!result ? <p className="text-sm text-muted">Validate readiness to view the resolved agent configuration summary.</p> : (
              <div className="space-y-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="positive">{result.status}</Badge>
                  <Badge>{result.version_status}</Badge>
                  <span className="text-xs text-muted">Version {result.version_number} · dry run {String(result.dry_run)}</span>
                </div>
                <p className="text-xs text-muted">Destination: <span className="font-mono text-ink">{result.destination_phone}</span></p>
                <pre className="max-h-52 overflow-auto rounded-xl bg-surface-2 p-3 text-xs">{JSON.stringify(result.configuration_summary, null, 2)}</pre>
              </div>
            )}
          </SectionCard>

          <SectionCard title="Dispatch result" description="Created call record for a real test call." bodyClassName="p-5">
            {!call ? <p className="text-sm text-muted">No real test call has been dispatched in this session.</p> : (
              <div className="space-y-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={call.status === 'completed' ? 'positive' : call.error_code ? 'danger' : 'info'}>{call.status}</Badge>
                  <span className="text-xs text-muted">{call.provider} · attempt {call.attempt_number}</span>
                </div>
                <p className="text-xs text-muted">Call ID: <span className="font-mono text-ink">{call.id}</span></p>
                <p className="text-xs text-muted">To {call.to_number} from {call.from_number || 'default number'}.</p>
                {call.error_message && <p className="text-xs text-rose-700">{call.error_message}</p>}
                <Link to={`/ai-calling/calls/${call.id}`} className="btn-primary inline-flex">Open call record</Link>
              </div>
            )}
          </SectionCard>
        </div>
      </div>
      {!loading && !agents.length && <p className="mt-5 text-sm text-muted">No agents available. <Link to="/ai-calling/agents" className="text-primary underline">Create an agent</Link> first.</p>}
    </div>
  )
}
