import { useCallback, useEffect, useState } from 'react'
import { ShieldCheck, Trash2 } from 'lucide-react'
import { Badge, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, Notice, RequestError } from './shared'

export default function ProvidersPage() {
  const [catalog, setCatalog] = useState([])
  const [gemini, setGemini] = useState(null)
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [geminiKey, setGeminiKey] = useState('')
  const [geminiReason, setGeminiReason] = useState('')
  const [twilioError, setTwilioError] = useState('')
  const [geminiError, setGeminiError] = useState('')
  const [twilioForm, setTwilioForm] = useState({
    accountSid: '',
    authToken: '',
    fromNumber: '',
    voiceUrl: '',
    webhookBaseUrl: '',
  })

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const [providerResponse, geminiResponse, statusResponse] = await Promise.all([
        api.get('/ai-calling/providers'),
        api.get('/ai-calling/voice-credentials'),
        api.get('/ai-calling/status').catch(() => ({ data: null })),
      ])
      setCatalog(providerResponse.data)
      setGemini(geminiResponse.data)
      setStatus(statusResponse.data)
      const twilioConfig = providerResponse.data.find((item) => item.name === 'twilio')?.connection?.config || {}
      setTwilioForm((current) => ({
        ...current,
        accountSid: '',
        authToken: '',
        fromNumber: twilioConfig.from_number || current.fromNumber || '',
        voiceUrl: twilioConfig.voice_url || current.voiceUrl || '',
        webhookBaseUrl: twilioConfig.webhook_base_url || current.webhookBaseUrl || '',
      }))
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

  const twilio = catalog.find((item) => item.name === 'twilio')
  const twilioConnection = twilio?.connection
  const sandbox = catalog.find((item) => item.name === 'sandbox')
  const liveHeld = status && !status.live_calling_enabled

  const saveGemini = async (event) => {
    event.preventDefault()
    setBusyKey('gemini-save')
    setGeminiError('')
    setNotice('')
    try {
      const response = await api.put('/ai-calling/voice-credentials', {
        api_key: geminiKey.trim(),
        reason: geminiReason.trim() || null,
      })
      setGemini(response.data)
      setGeminiKey('')
      setGeminiReason('')
      setNotice('Gemini API key saved for this workspace and encrypted at rest.')
      const statusResponse = await api.get('/ai-calling/status').catch(() => ({ data: null }))
      setStatus(statusResponse.data)
    } catch (requestError) {
      setGeminiError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const validateGemini = async () => {
    setBusyKey('gemini-validate')
    setGeminiError('')
    setNotice('')
    try {
      const response = await api.post('/ai-calling/voice-credentials/validate', {})
      setNotice(`Gemini credential validated with model ${response.data.model} (${response.data.source} source).`)
      await refresh()
    } catch (requestError) {
      setGeminiError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const removeGemini = async () => {
    if (!window.confirm('Remove the workspace Gemini API key? The platform environment fallback may still be used if configured.')) return
    setBusyKey('gemini-delete')
    setGeminiError('')
    setNotice('')
    try {
      const response = await api.delete('/ai-calling/voice-credentials')
      setGemini(response.data)
      setNotice('Workspace Gemini API key removed.')
    } catch (requestError) {
      setGeminiError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const saveTwilio = async (event) => {
    event.preventDefault()
    setTwilioError('')
    setNotice('')
    const hasSid = Boolean(twilioForm.accountSid.trim())
    const hasToken = Boolean(twilioForm.authToken.trim())
    if (hasSid !== hasToken) {
      setTwilioError('Enter both Account SID and Auth Token to replace credentials, or leave both blank to keep existing saved credentials.')
      return
    }
    if (!twilioConnection?.credentials_configured && !(hasSid && hasToken)) {
      setTwilioError('Twilio Account SID and Auth Token are required for the first connection.')
      return
    }
    setBusyKey('twilio-save')
    try {
      const payload = {
        name: twilioConnection?.name || 'Twilio',
        config: {
          from_number: twilioForm.fromNumber.trim(),
          voice_url: twilioForm.voiceUrl.trim(),
          webhook_base_url: twilioForm.webhookBaseUrl.trim(),
        },
      }
      if (hasSid && hasToken) {
        payload.credentials = {
          account_sid: twilioForm.accountSid.trim(),
          auth_token: twilioForm.authToken.trim(),
        }
      }
      const response = await api.put('/ai-calling/providers/twilio/connection', payload)
      setCatalog((current) => current.map((item) => item.name === 'twilio' ? { ...item, connection: response.data } : item))
      setTwilioForm((current) => ({ ...current, accountSid: '', authToken: '' }))
      setNotice('Twilio connection saved. Validate the account to confirm credentials and caller ID.')
    } catch (requestError) {
      setTwilioError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const validateTwilio = async () => {
    setBusyKey('twilio-validate')
    setTwilioError('')
    setNotice('')
    try {
      const response = await api.post('/ai-calling/providers/twilio/validate', {})
      setCatalog((current) => current.map((item) => item.name === 'twilio' ? { ...item, connection: response.data } : item))
      setNotice('Twilio connection validated successfully.')
    } catch (requestError) {
      setTwilioError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="Voice & telephony providers"
        description="Configure workspace-scoped encrypted Gemini Live and Twilio credentials, validate connections, and inspect runtime readiness."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      {loading && <p className="mb-4 text-sm text-muted">Loading provider configuration…</p>}
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>
      {liveHeld && (
        <Notice tone="warning">
          Live provider dispatch is currently held by operator gates. Provider credentials can be saved and validated, but real calls will not be dispatched until the deployment enables calling.
          {(status?.live_calling_blockers || []).map((blocker) => <p key={blocker} className="mt-1">• {blocker}</p>)}
        </Notice>
      )}
      <div className="mb-5 grid gap-4 sm:grid-cols-3">
        <div className="card p-4">
          <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Gemini Live</p>
          <p className="mt-1 text-lg font-bold text-ink">{gemini?.configured ? 'Configured' : 'Not configured'}</p>
          <p className="mt-1 text-xs text-muted">{gemini?.source === 'tenant' ? 'Workspace credential' : gemini?.source === 'environment' ? 'Platform env fallback' : 'No credential'} · {gemini?.model || 'model'}</p>
        </div>
        <div className="card p-4">
          <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Twilio</p>
          <p className="mt-1 text-lg font-bold text-ink">{twilioConnection?.status || 'Not configured'}</p>
          <p className="mt-1 text-xs text-muted">{twilioConnection?.config?.from_number || 'No caller ID saved'}</p>
        </div>
        <div className="card p-4">
          <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Sandbox provider</p>
          <p className="mt-1 text-lg font-bold text-ink">{sandbox?.available ? 'Available' : 'Unavailable'}</p>
          <p className="mt-1 text-xs text-muted">Use for safe non-carrier test flows</p>
        </div>
      </div>

      {gemini && (
        <div className="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-line bg-surface p-4 text-xs">
          <Badge tone={gemini.configured ? 'positive' : 'warning'}>{gemini.configured ? 'Gemini ready' : 'Gemini missing'}</Badge>
          <span className="text-muted">Source: {gemini.source === 'tenant' ? 'workspace' : gemini.source === 'environment' ? 'platform fallback' : 'none'}</span>
          {gemini.mask && <span className="font-mono text-ink-soft">{gemini.mask}</span>}
          <span className="text-muted">Model {gemini.model}</span>
          {gemini.rotated_at && <span className="text-muted">Rotated {formatDateTime(gemini.rotated_at)}</span>}
          {gemini.blockers?.length > 0 && <span className="w-full text-amber-800">{gemini.blockers.join(' · ')}</span>}
        </div>
      )}

      <div className="grid gap-5 xl:grid-cols-2">
        <SectionCard
          title="Gemini Live voice credentials"
          description="Workspace-scoped API key for Gemini Live. Secrets are encrypted and never returned in full. The platform environment fallback remains active until a workspace key is saved."
          bodyClassName="p-5"
        >
          {geminiError && <div className="mb-3"><RequestError>{geminiError}</RequestError></div>}
          <form className="space-y-3" onSubmit={saveGemini}>
            <label className="block text-xs font-semibold text-ink-soft">
              {gemini?.tenant_credential_configured ? 'Replace API key' : 'Gemini API key'}
              <input className="input mt-1" type="password" autoComplete="new-password" required value={geminiKey} onChange={(event) => setGeminiKey(event.target.value)} placeholder="AIza..." />
            </label>
            <label className="block text-xs font-semibold text-ink-soft">
              Change reason (optional, stored in audit)
              <input className="input mt-1" value={geminiReason} onChange={(event) => setGeminiReason(event.target.value)} placeholder="Initial setup, rotation, etc." />
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="submit" className="btn-primary" disabled={busyKey === 'gemini-save' || !geminiKey.trim()}>{busyKey === 'gemini-save' ? 'Saving…' : 'Save encrypted key'}</button>
              <button type="button" className="btn-secondary" disabled={!gemini?.configured || Boolean(busyKey)} onClick={() => void validateGemini()}><ShieldCheck size={14} /> {busyKey === 'gemini-validate' ? 'Validating…' : 'Validate credential'}</button>
              {gemini?.tenant_credential_configured && <button type="button" className="btn-secondary text-rose-600" disabled={Boolean(busyKey)} onClick={() => void removeGemini()}><Trash2 size={14} /> Remove workspace key</button>}
            </div>
          </form>
          <p className="mt-3 text-xs text-muted">Runtime ready: {gemini?.runtime_ready ? 'Yes' : 'No'}{gemini?.last_used_at ? ` · Last used ${formatDateTime(gemini.last_used_at)}` : ''}</p>
        </SectionCard>

        <SectionCard
          title="Twilio telephony connection"
          description="Workspace credentials, approved runtime URL, and callback base URL. Secret values are write-only."
          bodyClassName="p-5"
        >
          {twilioError && <div className="mb-3"><RequestError>{twilioError}</RequestError></div>}
          <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
            Live dispatch requires an approved provider runtime, public HTTPS callback base URL, and operator live-calling gates. Speech processing and vendor approval must be complete before production use.
          </div>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveTwilio}>
            <label className="text-xs font-semibold text-ink-soft">
              Account SID {twilioConnection?.credentials_configured ? '(leave blank to keep)' : ''}
              <input className="input mt-1" autoComplete="off" required={!twilioConnection?.credentials_configured} value={twilioForm.accountSid} onChange={(event) => setTwilioForm((current) => ({ ...current, accountSid: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Auth token {twilioConnection?.credentials_configured ? '(leave blank to keep)' : ''}
              <input className="input mt-1" type="password" autoComplete="new-password" required={!twilioConnection?.credentials_configured} value={twilioForm.authToken} onChange={(event) => setTwilioForm((current) => ({ ...current, authToken: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Caller ID / from number
              <input className="input mt-1" required placeholder="+91..." value={twilioForm.fromNumber} onChange={(event) => setTwilioForm((current) => ({ ...current, fromNumber: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Approved voice runtime URL
              <input className="input mt-1" type="url" required placeholder="https://..." value={twilioForm.voiceUrl} onChange={(event) => setTwilioForm((current) => ({ ...current, voiceUrl: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Public HTTPS ERP base URL
              <input className="input mt-1" type="url" required placeholder="https://erp.example.com" value={twilioForm.webhookBaseUrl} onChange={(event) => setTwilioForm((current) => ({ ...current, webhookBaseUrl: event.target.value }))} />
            </label>
            <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
              <button type="submit" className="btn-primary" disabled={busyKey === 'twilio-save'}>{busyKey === 'twilio-save' ? 'Saving…' : 'Save encrypted connection'}</button>
              <button type="button" className="btn-secondary" disabled={!twilioConnection?.credentials_configured || Boolean(busyKey)} onClick={() => void validateTwilio()}>{busyKey === 'twilio-validate' ? 'Validating…' : 'Validate Twilio account'}</button>
              {twilioConnection && <Badge tone={twilioConnection.status === 'active' ? 'positive' : twilioConnection.status === 'error' ? 'danger' : 'warning'}>{twilioConnection.status}</Badge>}
            </div>
          </form>
          {twilioConnection && (
            <div className="mt-3 space-y-1 text-xs text-muted">
              {twilioConnection.credentials_hint && <p>Saved credential hint: {twilioConnection.credentials_hint}</p>}
              {twilioConnection.last_validated_at && <p>Last validated {formatDateTime(twilioConnection.last_validated_at)}</p>}
              {twilioConnection.last_error && <p className="text-rose-700">{twilioConnection.last_error}</p>}
            </div>
          )}
        </SectionCard>
      </div>
    </div>
  )
}
