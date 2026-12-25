import { useCallback, useEffect, useState } from 'react'
import { MessageSquare, RefreshCw, ShieldCheck, Trash2 } from 'lucide-react'
import { Badge, PageHeader, SectionCard, Spinner } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { useAuth } from '../../store/auth'

const emptyAccount = { phone_number_id: '', waba_id: '', display_phone_number: '', verified_name: '', access_token: '', is_default: true }
const emptyTemplate = { name: '', language: 'en', provider_category: 'utility', provider_template_name: '', body: 'Hello {{name}}, ', description: '' }
const emptyCampaign = { name: '', segment_id: '', template_id: '', whatsapp_account_id: '', scheduled_at: '', rate_limit_per_minute: 60, batch_size: 100, max_attempts: 3, retry_backoff_seconds: 300 }
const emptyTest = { recipient_id: '', variables: '{"name": "Test"}' }
const emptySuppression = { channel: 'whatsapp', address: '', reason: 'manual', notes: '' }

export default function WhatsAppAutomationPage() {
  const whatsappEnabled = useAuth((state) => state.hasFeature('features.module.marketing.whatsapp.enabled'))
  const [accounts, setAccounts] = useState([])
  const [templates, setTemplates] = useState([])
  const [campaigns, setCampaigns] = useState([])
  const [segments, setSegments] = useState([])
  const [suppressions, setSuppressions] = useState([])
  const [accountForm, setAccountForm] = useState(emptyAccount)
  const [templateForm, setTemplateForm] = useState(emptyTemplate)
  const [campaignForm, setCampaignForm] = useState(emptyCampaign)
  const [suppressForm, setSuppressForm] = useState(emptySuppression)
  const [mappingDrafts, setMappingDrafts] = useState({})
  const [testForms, setTestForms] = useState({})
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [report, setReport] = useState(null)
  const [ledger, setLedger] = useState(null)

  const refresh = useCallback(async () => {
    try {
      const [accountRes, templateRes, campaignRes, segmentRes, suppressionRes] = await Promise.all([
        api.get('/integrations/whatsapp/accounts', { params: { size: 100 } }),
        api.get('/marketing/templates', { params: { channel: 'whatsapp', size: 100 } }),
        api.get('/marketing/campaigns', { params: { channel: 'whatsapp', size: 100 } }),
        api.get('/marketing/segments', { params: { size: 100 } }),
        api.get('/marketing/suppressions', { params: { size: 100 } }),
      ])
      setAccounts(accountRes.data?.items ?? [])
      setTemplates(templateRes.data?.items ?? [])
      setCampaigns(campaignRes.data?.items ?? [])
      setSegments(segmentRes.data?.items ?? [])
      setSuppressions(suppressionRes.data?.items ?? [])
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  const run = async (key, message, action) => {
    setBusy(key)
    setError('')
    setNotice('')
    try {
      const result = await action()
      if (message) setNotice(typeof message === 'function' ? message(result) : message)
      await refresh()
      return result
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  const connectAccount = (event) => {
    event.preventDefault()
    void run('account-connect', 'WhatsApp account connected. Encrypted credentials are stored for this workspace.', async () => {
      await api.post('/integrations/whatsapp/accounts', accountForm)
      setAccountForm(emptyAccount)
    })
  }

  const accountAction = (accountId, action, message) => {
    void run(`account-${accountId}-${action}`, message, () => api.post(`/integrations/whatsapp/accounts/${accountId}/${action}`))
  }

  const makeDefault = (accountId) => {
    void run(`account-${accountId}-default`, 'Default WhatsApp account updated.', () => api.patch(`/integrations/whatsapp/accounts/${accountId}`, { is_default: true }))
  }

  const renameAccount = (account) => {
    const verifiedName = window.prompt('Verified business name', account.verified_name || '')
    if (verifiedName === null) return
    void run(`account-${account.id}-rename`, 'Account display name updated.', () => api.patch(`/integrations/whatsapp/accounts/${account.id}`, { verified_name: verifiedName.trim() || null }))
  }

  const createTemplate = (event) => {
    event.preventDefault()
    void run('template-create', 'WhatsApp template drafted. Submit it to Meta, then sync or wait for approval.', async () => {
      await api.post('/marketing/templates', { ...templateForm, channel: 'whatsapp' })
      setTemplateForm(emptyTemplate)
    })
  }

  const saveMapping = (template, version) => {
    const raw = mappingDrafts[version.id] ?? (version.parameter_mapping?.body || []).join(', ')
    const names = raw.split(',').map((item) => item.trim()).filter(Boolean)
    void run(`mapping-${version.id}`, 'Template variable mapping saved.', async () => {
      await api.patch(`/marketing/templates/${template.id}`, {
        parameter_mapping: { ...(version.parameter_mapping || {}), body: names },
      })
      setMappingDrafts((drafts) => {
        const next = { ...drafts }
        delete next[version.id]
        return next
      })
    })
  }

  const createCampaign = (event) => {
    event.preventDefault()
    void run('campaign-create', 'WhatsApp campaign created in draft.', async () => {
      await api.post('/marketing/campaigns', {
        ...campaignForm,
        channel: 'whatsapp',
        budget: 0,
        segment_id: campaignForm.segment_id || null,
        template_id: campaignForm.template_id || null,
        whatsapp_account_id: campaignForm.whatsapp_account_id || null,
        scheduled_at: campaignForm.scheduled_at ? new Date(campaignForm.scheduled_at).toISOString() : null,
        rate_limit_per_minute: Number(campaignForm.rate_limit_per_minute),
        batch_size: Number(campaignForm.batch_size),
        max_attempts: Number(campaignForm.max_attempts),
        retry_backoff_seconds: Number(campaignForm.retry_backoff_seconds),
      })
      setCampaignForm(emptyCampaign)
    })
  }

  const campaignAction = (campaignId, action) => {
    const label = { report: 'Report', pause: 'paused', resume: 'resumed', process: 'batch processed', launch: 'launched', approve: 'approved' }[action] || action
    void run(`campaign-${campaignId}-${action}`, `Campaign ${label}.`, async () => {
      const response = await api.post(`/marketing/campaigns/${campaignId}/${action}`)
      if (action === 'report') setReport(response.data)
      return response
    })
  }

  const loadLedger = (campaign) => {
    void run(`ledger-${campaign.id}`, '', async () => {
      const response = await api.get(`/marketing/campaigns/${campaign.id}/recipients`, { params: { size: 200 } })
      setLedger({ campaign, items: response.data?.items ?? [] })
    })
  }

  const replayRecipient = (recipient) => {
    void run(`replay-${recipient.id}`, 'Recipient re-queued for delivery.', async () => {
      await api.post(`/marketing/recipients/${recipient.id}/replay`)
      const response = await api.get(`/marketing/campaigns/${ledger.campaign.id}/recipients`, { params: { size: 200 } })
      setLedger({ campaign: ledger.campaign, items: response.data?.items ?? [] })
    })
  }

  const testSend = (campaignId) => {
    const form = testForms[campaignId] ?? emptyTest
    let variables
    try { variables = JSON.parse(form.variables || '{}') } catch { setError('Test variables must be valid JSON'); return }
    void run(`test-${campaignId}`, (result) => `Test send result: ${result.data?.status || 'completed'}`, async () =>
      api.post(`/marketing/campaigns/${campaignId}/test-send`, {
        recipient_type: 'lead',
        recipient_id: form.recipient_id,
        variables,
      }),
    )
  }

  const createSuppression = (event) => {
    event.preventDefault()
    void run('suppression-create', 'WhatsApp recipient suppressed. Future sends will skip this number.', async () => {
      await api.post('/marketing/suppressions', suppressForm)
      setSuppressForm(emptySuppression)
    })
  }

  const toggleSuppression = (suppression) => {
    void run(`suppression-${suppression.id}`, suppression.is_active ? 'Suppression deactivated.' : 'Suppression reactivated.', () =>
      api.patch(`/marketing/suppressions/${suppression.id}`, { is_active: !suppression.is_active }))
  }

  const latestVersion = (template) => template.latest_version || (template.versions?.length ? template.versions[template.versions.length - 1] : null)
  const writesDisabled = Boolean(busy) || !whatsappEnabled

  return (
    <div>
      <PageHeader
        eyebrow="Growth · WhatsApp"
        title="WhatsApp automation"
        description="Connect Meta WhatsApp Business accounts, manage approved templates, run opted-in bulk campaigns, and inspect delivery results."
        actions={<button type="button" className="btn-secondary" onClick={() => void refresh()}><RefreshCw size={14} /> Refresh</button>}
      />
      {!whatsappEnabled && <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">WhatsApp automation is disabled for this workspace. Enable `features.module.marketing.whatsapp.enabled` in Settings to connect accounts or launch campaigns.</div>}
      {notice && <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">{notice}</div>}
      {error && <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900">{error}</div>}
      {loading && <div className="mb-4 flex items-center gap-2 text-sm text-muted"><Spinner className="h-4 w-4" /> Loading WhatsApp workspace…</div>}

      <div className="grid gap-5 xl:grid-cols-2">
        <SectionCard title="WhatsApp Business accounts" description="Workspace-scoped Meta phone numbers. Tokens are encrypted and write-only." bodyClassName="p-5">
          <div className="space-y-3">
            {accounts.length === 0 && <p className="text-sm text-muted">No WhatsApp account connected yet.</p>}
            {accounts.map((account) => {
              const metadata = account.provider_metadata || {}
              return (
                <div key={account.id} className="rounded-xl border border-line p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="text-sm font-bold text-ink">{account.verified_name || account.display_phone_number || account.phone_number_id}</p>
                      <p className="text-xs text-muted">Phone ID {account.phone_number_id} · WABA {account.waba_id || '—'} · {account.display_phone_number || 'No display number'}</p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Badge tone={account.is_active ? 'positive' : 'neutral'}>{account.is_active ? (account.is_default ? 'default' : 'active') : 'disconnected'}</Badge>
                      {metadata.health && <Badge tone={metadata.health === 'healthy' ? 'positive' : 'warning'}>{metadata.health}</Badge>}
                    </div>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2 text-xs text-muted">
                    <span>Token: {account.token_configured ? `configured${account.token_hint ? ` (${account.token_hint})` : ''}` : 'missing'}</span>
                    <span>Quality: {account.quality_rating || '—'}</span>
                    <span>Tier: {account.messaging_limit_tier || '—'}</span>
                    <span>Webhooks: {account.webhook_subscribed_at ? `subscribed ${new Date(account.webhook_subscribed_at).toLocaleString('en-IN')}` : 'not confirmed'}</span>
                    {account.last_synced_at && <span>Synced {new Date(account.last_synced_at).toLocaleString('en-IN')}</span>}
                  </div>
                  {metadata.restriction && <p className="mt-2 text-xs text-rose-700">Meta restriction: {metadata.restriction}</p>}
                  {account.is_active && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => accountAction(account.id, 'refresh', 'Account status refreshed from Meta.')}>Refresh status</button>
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => accountAction(account.id, 'validate', 'Account validated with Meta.')}>Validate</button>
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => accountAction(account.id, 'subscribe', 'Meta webhook subscription confirmed.')}>Subscribe webhooks</button>
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => accountAction(account.id, 'sync-templates', 'Templates synced from Meta.')}>Sync templates</button>
                      {!account.is_default && <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => makeDefault(account.id)}>Make default</button>}
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => renameAccount(account)}>Rename</button>
                      <button type="button" className="btn-secondary text-rose-600" disabled={writesDisabled} onClick={() => { if (window.confirm('Disconnect this WhatsApp account and revoke its stored token?')) void run(`disconnect-${account.id}`, 'Account disconnected.', () => api.post(`/integrations/whatsapp/accounts/${account.id}/disconnect`)) }}><Trash2 size={14} /> Disconnect</button>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
          <form className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-2" onSubmit={connectAccount}>
            <p className="text-xs font-bold uppercase tracking-wider text-muted sm:col-span-2">Connect Meta account manually</p>
            <label className="text-xs font-semibold text-ink-soft">Phone number ID<input required className="input mt-1" value={accountForm.phone_number_id} onChange={(e) => setAccountForm({ ...accountForm, phone_number_id: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">WABA ID<input required className="input mt-1" value={accountForm.waba_id} onChange={(e) => setAccountForm({ ...accountForm, waba_id: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">Display phone number<input className="input mt-1" placeholder="+91..." value={accountForm.display_phone_number} onChange={(e) => setAccountForm({ ...accountForm, display_phone_number: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">Verified business name<input className="input mt-1" value={accountForm.verified_name} onChange={(e) => setAccountForm({ ...accountForm, verified_name: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">Permanent Meta access token<input required type="password" autoComplete="new-password" className="input mt-1" value={accountForm.access_token} onChange={(e) => setAccountForm({ ...accountForm, access_token: e.target.value })} /></label>
            <div className="sm:col-span-2"><button type="submit" className="btn-primary" disabled={busy === 'account-connect' || !whatsappEnabled}>{busy === 'account-connect' ? 'Connecting…' : 'Save encrypted account'}</button></div>
          </form>
        </SectionCard>

        <SectionCard title="Meta-verified templates" description="Templates require Meta approval before campaigns can use them. Map imported placeholders to allowed variables such as {{name}} and {{company_name}}." bodyClassName="p-5">
          <div className="space-y-3">
            {templates.length === 0 && <p className="text-sm text-muted">No WhatsApp templates yet.</p>}
            {templates.map((template) => {
              const version = latestVersion(template)
              const bodyMapping = version?.parameter_mapping?.body || []
              const hasUnmapped = bodyMapping.some((name) => /^param_\d+$/.test(name))
              return (
                <div key={template.id} className="rounded-xl border border-line p-4">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-bold text-ink">{template.name}</p>
                      <p className="text-xs text-muted">{(template.language || version?.language || 'en')} · {version?.provider_category || 'marketing'} · Meta name {version?.provider_template_name || 'auto'} · Components {version?.provider_components?.length || 0}</p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Badge tone={template.status === 'approved' ? 'positive' : template.status === 'rejected' ? 'danger' : 'warning'}>{template.status}</Badge>
                      {version && <Badge tone={version.provider_status === 'approved' ? 'positive' : version.provider_status === 'rejected' ? 'danger' : 'warning'}>meta {version.provider_status}</Badge>}
                    </div>
                  </div>
                  <p className="mt-2 whitespace-pre-wrap rounded-lg bg-surface-2 p-2 text-xs text-ink-soft">{version?.body}</p>
                  {version?.provider_rejected_reason && <p className="mt-2 text-xs text-rose-700">Rejected: {version.provider_rejected_reason}</p>}
                  {version && (hasUnmapped || bodyMapping.length > 0) && (
                    <div className="mt-3 rounded-lg border border-line bg-surface-2 p-3">
                      <p className="text-xs font-semibold text-ink">Body variable mapping</p>
                      <p className="mt-1 text-[11px] text-muted">Comma-separated variable names in Meta placeholder order{hasUnmapped ? '. Imported placeholders must be remapped before launch.' : '.'}</p>
                      <div className="mt-2 flex flex-wrap gap-2">
                        <input className="input flex-1" placeholder="name, company_name" value={mappingDrafts[version.id] ?? bodyMapping.join(', ')} onChange={(e) => setMappingDrafts({ ...mappingDrafts, [version.id]: e.target.value })} />
                        <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => saveMapping(template, version)}>Save mapping</button>
                      </div>
                    </div>
                  )}
                  {version && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => void run(`submit-${version.id}`, 'Template submitted to Meta.', () => api.post(`/marketing/templates/${template.id}/versions/${version.id}/submit`))}>Submit to Meta</button>
                      <button type="button" className="btn-secondary" disabled={writesDisabled || template.status === 'approved'} onClick={() => void run(`approve-${version.id}`, 'Template approved locally.', () => api.post(`/marketing/templates/${template.id}/versions/${version.id}/approve`, { provider_status: 'approved' }))}><ShieldCheck size={14} /> Approve local</button>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
          <form className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-2" onSubmit={createTemplate}>
            <p className="text-xs font-bold uppercase tracking-wider text-muted sm:col-span-2">Create WhatsApp template</p>
            <label className="text-xs font-semibold text-ink-soft">Display name<input required className="input mt-1" value={templateForm.name} onChange={(e) => setTemplateForm({ ...templateForm, name: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">Meta template name<input className="input mt-1" placeholder="order_update" value={templateForm.provider_template_name} onChange={(e) => setTemplateForm({ ...templateForm, provider_template_name: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">Language code<input required className="input mt-1" value={templateForm.language} onChange={(e) => setTemplateForm({ ...templateForm, language: e.target.value })} /></label>
            <label className="text-xs font-semibold text-ink-soft">Category<select className="input mt-1" value={templateForm.provider_category} onChange={(e) => setTemplateForm({ ...templateForm, provider_category: e.target.value })}><option value="utility">Utility</option><option value="marketing">Marketing</option><option value="authentication">Authentication</option></select></label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">Body<textarea required rows={3} className="input mt-1" value={templateForm.body} onChange={(e) => setTemplateForm({ ...templateForm, body: e.target.value })} /></label>
            <div className="sm:col-span-2"><button type="submit" className="btn-primary" disabled={busy === 'template-create' || !whatsappEnabled}>{busy === 'template-create' ? 'Creating…' : 'Create template draft'}</button></div>
          </form>
        </SectionCard>
      </div>

      <SectionCard className="mt-5" title="WhatsApp campaigns" description="Select an approved template, a segment and a default-enabled WhatsApp account. Approved campaigns with a future schedule launch automatically when due; Launch starts immediately." bodyClassName="p-5">
        <div className="space-y-3">
          {campaigns.length === 0 && <p className="text-sm text-muted">No WhatsApp campaigns yet.</p>}
          {campaigns.map((campaign) => {
            const form = testForms[campaign.id] ?? emptyTest
            return (
              <div key={campaign.id} className="rounded-xl border border-line p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-bold text-ink">{campaign.name}</p>
                    <p className="text-xs text-muted">Account {accounts.find((a) => a.id === campaign.whatsapp_account_id)?.display_phone_number || accounts.find((a) => a.id === campaign.whatsapp_account_id)?.verified_name || 'auto'} · Account ID {campaign.whatsapp_account_id || '—'}{campaign.scheduled_at ? ` · scheduled ${new Date(campaign.scheduled_at).toLocaleString('en-IN')}` : ''}</p>
                    {campaign.last_error && <p className="mt-1 text-xs text-rose-700">{campaign.last_error}</p>}
                  </div>
                  <Badge tone={campaign.status === 'completed' ? 'positive' : campaign.status === 'running' ? 'sky' : campaign.status === 'paused' ? 'warning' : 'neutral'}>{campaign.status}</Badge>
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" className="btn-secondary" disabled={writesDisabled || campaign.status !== 'draft'} onClick={() => campaignAction(campaign.id, 'approve')}>Approve</button>
                  <button type="button" className="btn-secondary" disabled={writesDisabled || !['approved', 'scheduled', 'paused'].includes(campaign.status)} onClick={() => campaignAction(campaign.id, 'launch')}>Launch</button>
                  <button type="button" className="btn-secondary" disabled={writesDisabled || campaign.status !== 'running'} onClick={() => campaignAction(campaign.id, 'process')}>Process batch</button>
                  <button type="button" className="btn-secondary" disabled={writesDisabled || campaign.status !== 'running'} onClick={() => campaignAction(campaign.id, 'pause')}>Pause</button>
                  <button type="button" className="btn-secondary" disabled={writesDisabled || campaign.status !== 'paused'} onClick={() => campaignAction(campaign.id, 'resume')}>Resume</button>
                  <button type="button" className="btn-secondary" disabled={Boolean(busy)} onClick={() => campaignAction(campaign.id, 'report')}>Report</button>
                  <button type="button" className="btn-secondary" disabled={Boolean(busy)} onClick={() => loadLedger(campaign)}>Delivery ledger</button>
                </div>
                {['approved', 'scheduled', 'running', 'paused'].includes(campaign.status) && (
                  <div className="mt-3 grid gap-2 border-t border-line pt-3 sm:grid-cols-[1fr_1fr_auto]">
                    <input className="input" placeholder="Test lead UUID" value={form.recipient_id} onChange={(e) => setTestForms({ ...testForms, [campaign.id]: { ...form, recipient_id: e.target.value } })} />
                    <input className="input" placeholder='{"name":"Test"}' value={form.variables} onChange={(e) => setTestForms({ ...testForms, [campaign.id]: { ...form, variables: e.target.value } })} />
                    <button type="button" className="btn-secondary" disabled={writesDisabled || !form.recipient_id} onClick={() => testSend(campaign.id)}>Send test</button>
                  </div>
                )}
              </div>
            )
          })}
        </div>
        {ledger && (
          <div className="mt-4 overflow-x-auto rounded-xl border border-line">
            <div className="flex items-center justify-between border-b border-line bg-surface-2 px-4 py-2 text-xs">
              <p className="font-bold text-ink">Delivery ledger · {ledger.campaign.name}</p>
              <button type="button" className="text-muted hover:text-ink" onClick={() => setLedger(null)}>Close</button>
            </div>
            {ledger.items.length === 0 ? <p className="p-4 text-sm text-muted">No recipients snapshotted yet.</p> : (
              <table className="w-full text-left text-xs">
                <thead className="text-muted"><tr><th className="px-4 py-2">Address</th><th className="px-4 py-2">Campaign status</th><th className="px-4 py-2">Meta status</th><th className="px-4 py-2">Attempts</th><th className="px-4 py-2">Provider message ID</th><th className="px-4 py-2">Error</th><th className="px-4 py-2">Action</th></tr></thead>
                <tbody>
                  {ledger.items.map((row) => (
                    <tr key={row.id} className="border-t border-line">
                      <td className="px-4 py-2 font-mono text-[11px]">{row.address}</td>
                      <td className="px-4 py-2"><Badge tone={row.status === 'read' || row.status === 'converted' ? 'positive' : row.status === 'failed' || row.status === 'dead_letter' ? 'danger' : row.status === 'skipped' || row.status === 'suppressed' || row.status === 'opted_out' ? 'warning' : 'neutral'}>{row.status}</Badge></td>
                      <td className="px-4 py-2">{row.provider_status || '—'}</td>
                      <td className="px-4 py-2">{row.attempts}/{row.max_attempts}{row.replay_count ? ` · replay ${row.replay_count}` : ''}</td>
                      <td className="px-4 py-2 font-mono text-[10px]">{row.provider_message_id || '—'}</td>
                      <td className="px-4 py-2 text-rose-700">{row.provider_error_detail || row.last_error || row.reason || '—'}</td>
                      <td className="px-4 py-2">
                        {['failed', 'dead_letter'].includes(row.status) && (
                          <button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => replayRecipient(row)}>Replay</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
        {report && (
          <div className="mt-4 rounded-xl border border-line bg-surface-2 p-4 text-xs">
            <p className="font-bold text-ink">Latest report · {report.status}</p>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
              {['total', 'sent', 'delivered', 'read', 'failed', 'skipped', 'suppressed', 'opted_out', 'deferred', 'converted'].map((key) => <span key={key}>{key}: <b>{report[key] ?? 0}</b></span>)}
            </div>
            <p className="mt-2 text-muted">Delivery rate: <b>{Number(report.delivery_rate || 0).toFixed(1)}%</b> · Conversion value: <b>{report.conversion_value ?? 0}</b></p>
          </div>
        )}
        <form className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-2 lg:grid-cols-4" onSubmit={createCampaign}>
          <p className="text-xs font-bold uppercase tracking-wider text-muted lg:col-span-4">Create WhatsApp campaign</p>
          <label className="text-xs font-semibold text-ink-soft lg:col-span-2">Campaign name<input required className="input mt-1" value={campaignForm.name} onChange={(e) => setCampaignForm({ ...campaignForm, name: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft lg:col-span-2">Scheduled launch (optional)<input type="datetime-local" className="input mt-1" value={campaignForm.scheduled_at} onChange={(e) => setCampaignForm({ ...campaignForm, scheduled_at: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft">WhatsApp account<select required className="input mt-1" value={campaignForm.whatsapp_account_id} onChange={(e) => setCampaignForm({ ...campaignForm, whatsapp_account_id: e.target.value })}><option value="">Select account</option>{accounts.filter((a) => a.is_active).map((a) => <option key={a.id} value={a.id}>{a.display_phone_number || a.verified_name || a.phone_number_id}{a.is_default ? ' · default' : ''}</option>)}</select></label>
          <label className="text-xs font-semibold text-ink-soft">Segment<select required className="input mt-1" value={campaignForm.segment_id} onChange={(e) => setCampaignForm({ ...campaignForm, segment_id: e.target.value })}><option value="">Select segment</option>{segments.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          <label className="text-xs font-semibold text-ink-soft">Template<select required className="input mt-1" value={campaignForm.template_id} onChange={(e) => setCampaignForm({ ...campaignForm, template_id: e.target.value })}><option value="">Select approved template</option>{templates.filter((t) => t.status === 'approved').map((t) => <option key={t.id} value={t.id}>{t.name} · {t.language}</option>)}</select></label>
          <label className="text-xs font-semibold text-ink-soft">Rate limit / minute<input type="number" min="1" className="input mt-1" value={campaignForm.rate_limit_per_minute} onChange={(e) => setCampaignForm({ ...campaignForm, rate_limit_per_minute: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft">Batch size<input type="number" min="1" className="input mt-1" value={campaignForm.batch_size} onChange={(e) => setCampaignForm({ ...campaignForm, batch_size: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft">Max attempts<input type="number" min="1" className="input mt-1" value={campaignForm.max_attempts} onChange={(e) => setCampaignForm({ ...campaignForm, max_attempts: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft">Retry backoff seconds<input type="number" min="0" className="input mt-1" value={campaignForm.retry_backoff_seconds} onChange={(e) => setCampaignForm({ ...campaignForm, retry_backoff_seconds: e.target.value })} /></label>
          <div className="lg:col-span-4"><button type="submit" className="btn-primary" disabled={busy === 'campaign-create' || !whatsappEnabled}><MessageSquare size={14} /> {busy === 'campaign-create' ? 'Creating…' : 'Create campaign'}</button></div>
        </form>
      </SectionCard>

      <SectionCard className="mt-5" title="WhatsApp suppression list" description="Inbound STOP replies and manual suppressions block future marketing sends. Deactivate only with explicit recipient consent." bodyClassName="p-5">
        <div className="overflow-x-auto rounded-xl border border-line">
          {suppressions.length === 0 ? <p className="p-4 text-sm text-muted">No suppressed WhatsApp recipients.</p> : (
            <table className="w-full text-left text-xs">
              <thead className="text-muted"><tr><th className="px-4 py-2">Address</th><th className="px-4 py-2">Reason</th><th className="px-4 py-2">Source</th><th className="px-4 py-2">Status</th><th className="px-4 py-2">Updated</th><th className="px-4 py-2">Action</th></tr></thead>
              <tbody>
                {suppressions.map((row) => (
                  <tr key={row.id} className="border-t border-line">
                    <td className="px-4 py-2 font-mono text-[11px]">{row.address}</td>
                    <td className="px-4 py-2">{row.reason}</td>
                    <td className="px-4 py-2 text-muted">{row.source || '—'}</td>
                    <td className="px-4 py-2"><Badge tone={row.is_active ? 'warning' : 'neutral'}>{row.is_active ? 'suppressed' : 'inactive'}</Badge></td>
                    <td className="px-4 py-2 text-muted">{new Date(row.created_at).toLocaleString('en-IN')}</td>
                    <td className="px-4 py-2"><button type="button" className="btn-secondary" disabled={writesDisabled} onClick={() => toggleSuppression(row)}>{row.is_active ? 'Deactivate' : 'Reactivate'}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <form className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-2 lg:grid-cols-4" onSubmit={createSuppression}>
          <p className="text-xs font-bold uppercase tracking-wider text-muted lg:col-span-4">Add suppression</p>
          <label className="text-xs font-semibold text-ink-soft">Phone number<input required className="input mt-1" placeholder="+91..." value={suppressForm.address} onChange={(e) => setSuppressForm({ ...suppressForm, address: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft">Reason<input required className="input mt-1" value={suppressForm.reason} onChange={(e) => setSuppressForm({ ...suppressForm, reason: e.target.value })} /></label>
          <label className="text-xs font-semibold text-ink-soft lg:col-span-2">Notes<input className="input mt-1" value={suppressForm.notes} onChange={(e) => setSuppressForm({ ...suppressForm, notes: e.target.value })} /></label>
          <div className="lg:col-span-4"><button type="submit" className="btn-primary" disabled={busy === 'suppression-create' || !whatsappEnabled}>{busy === 'suppression-create' ? 'Saving…' : 'Add to suppression list'}</button></div>
        </form>
      </SectionCard>
    </div>
  )
}
