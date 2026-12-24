import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, CalendarClock, Pause, Play, Plus, Upload, Users } from 'lucide-react'
import { Badge, LoadingBlock, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, parseContactsCsv } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const statusTone = {
  pending: 'warning',
  queued: 'info',
  completed: 'positive',
  failed: 'danger',
  skipped: 'warning',
  suppressed: 'danger',
}

export default function CampaignDetailPage() {
  const { campaignId } = useParams()
  const [campaign, setCampaign] = useState(null)
  const [recipients, setRecipients] = useState([])
  const [contacts, setContacts] = useState([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [recipientStatusFilter, setRecipientStatusFilter] = useState('')
  const [contactSearch, setContactSearch] = useState('')
  const [selectedContactIds, setSelectedContactIds] = useState([])
  const [addOpen, setAddOpen] = useState(false)
  const [addTab, setAddTab] = useState('existing')
  const [addError, setAddError] = useState('')
  const [addResult, setAddResult] = useState(null)
  const [importText, setImportText] = useState('')
  const [importDefaults, setImportDefaults] = useState({
    consent_status: 'consented',
    consent_source: '',
    consent_at: '',
    timezone: 'Asia/Kolkata',
    language: 'en',
  })
  const [editOpen, setEditOpen] = useState(false)
  const [editForm, setEditForm] = useState({ name: '', description: '', provider: '', from_number: '' })
  const [scheduleAt, setScheduleAt] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const [campaignResponse, recipientResponse, contactResponse] = await Promise.all([
        api.get(`/ai-calling/campaigns/${campaignId}`),
        api.get(`/ai-calling/campaigns/${campaignId}/recipients`),
        api.get('/ai-calling/contacts'),
      ])
      setCampaign(campaignResponse.data)
      setRecipients(recipientResponse.data)
      setContacts(contactResponse.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [campaignId])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    if (!addOpen || addTab !== 'csv') return
    setAddError('')
  }, [addOpen, addTab])

  const importPreview = useMemo(() => parseContactsCsv(importText, { ...importDefaults, source: 'campaign_import' }), [importDefaults, importText])
  const filteredRecipients = useMemo(() => (
    recipientStatusFilter ? recipients.filter((item) => item.status === recipientStatusFilter) : recipients
  ), [recipientStatusFilter, recipients])
  const recipientStats = useMemo(() => recipients.reduce((accumulator, item) => {
    accumulator[item.status] = (accumulator[item.status] || 0) + 1
    return accumulator
  }, {}), [recipients])
  const filteredContacts = useMemo(() => {
    const needle = contactSearch.trim().toLowerCase()
    if (!needle) return contacts
    return contacts.filter((contact) => [contact.full_name, contact.phone, contact.email, contact.company].some((value) => String(value || '').toLowerCase().includes(needle)))
  }, [contactSearch, contacts])
  const isDraft = campaign?.status === 'draft'

  const openAddModal = () => {
    setAddTab('existing')
    setAddError('')
    setAddResult(null)
    setSelectedContactIds([])
    setAddOpen(true)
  }

  const refreshAfterAdd = async () => {
    const campaignResponse = await api.get(`/ai-calling/campaigns/${campaignId}`)
    setCampaign(campaignResponse.data)
    const recipientResponse = await api.get(`/ai-calling/campaigns/${campaignId}/recipients`)
    setRecipients(recipientResponse.data)
  }

  const addSelectedContacts = async () => {
    if (!selectedContactIds.length) {
      setAddError('Select at least one contact.')
      return
    }
    setBusyKey('add-existing')
    setAddError('')
    setAddResult(null)
    try {
      const response = await api.post(`/ai-calling/campaigns/${campaignId}/recipients`, { contact_ids: selectedContactIds })
      setAddResult(response.data)
      setSelectedContactIds([])
      setNotice(`Added ${response.data.created} recipient${response.data.created === 1 ? '' : 's'}.`)
      await refreshAfterAdd()
    } catch (requestError) {
      setAddError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const importRecipients = async () => {
    if (!importPreview.contacts.length) {
      setAddError('No valid contacts found. Paste CSV with at least a phone column.')
      return
    }
    const invalidConsent = importPreview.contacts.find((contact) => (
      contact.consent_status === 'consented' && (!contact.consent_source || !contact.consent_at)
    ))
    if (invalidConsent) {
      setAddError(`Consented contact ${invalidConsent.phone} needs both a consent source and consent timestamp. Set import defaults or add columns.`)
      return
    }
    setBusyKey('add-csv')
    setAddError('')
    setAddResult(null)
    try {
      const response = await api.post(`/ai-calling/campaigns/${campaignId}/recipients`, { recipients: importPreview.contacts })
      setAddResult(response.data)
      setImportText('')
      setNotice(`Bulk add complete: ${response.data.created} recipient${response.data.created === 1 ? '' : 's'} created.`)
      await refreshAfterAdd()
      const contactResponse = await api.get('/ai-calling/contacts')
      setContacts(contactResponse.data)
    } catch (requestError) {
      setAddError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const scheduleCampaign = async () => {
    setBusyKey('schedule')
    setError('')
    setNotice('')
    try {
      const payload = {}
      if (scheduleAt) payload.scheduled_start_at = new Date(scheduleAt).toISOString()
      const response = await api.post(`/ai-calling/campaigns/${campaignId}/schedule`, payload)
      setNotice(response.data.status === 'scheduled' ? `Campaign scheduled for ${formatDateTime(response.data.scheduled_start_at)}.` : 'Campaign started and pending recipients were queued.')
      setScheduleAt('')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const pauseCampaign = async () => {
    setBusyKey('pause')
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/campaigns/${campaignId}/pause`, {})
      setNotice('Campaign paused. Queued calls were cancelled and recipients reset to pending.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const resumeCampaign = async () => {
    setBusyKey('resume')
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/campaigns/${campaignId}/resume`, {})
      setNotice('Campaign resumed and pending recipients were queued.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const openEdit = () => {
    setEditForm({
      name: campaign.name || '',
      description: campaign.description || '',
      provider: campaign.provider || '',
      from_number: campaign.from_number || '',
    })
    setError('')
    setEditOpen(true)
  }

  const saveEdit = async (event) => {
    event.preventDefault()
    setBusyKey('edit')
    setError('')
    try {
      const payload = {
        name: editForm.name,
        description: editForm.description || null,
        provider: editForm.provider || null,
        from_number: editForm.from_number || null,
      }
      await api.patch(`/ai-calling/campaigns/${campaignId}`, payload)
      setEditOpen(false)
      setNotice('Campaign settings updated.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  if (loading) return <LoadingBlock label="Loading campaign…" />
  if (!campaign) return <RequestError>{error || 'Campaign not found.'}</RequestError>

  return (
    <div>
      <CallingPageHeader
        title={campaign.name}
        description={campaign.description || 'Campaign recipients, scheduling, and execution controls.'}
        onRefresh={refresh}
        refreshing={refreshing}
        actions={(
          <>
            <button type="button" className="btn-secondary" onClick={() => navigate('/ai-calling/campaigns')}><ArrowLeft size={15} /> Back</button>
            {isDraft && <button type="button" className="btn-secondary" onClick={openEdit}>Edit settings</button>}
          </>
        )}
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Badge tone={campaign.status === 'running' || campaign.status === 'completed' ? 'positive' : campaign.status === 'paused' ? 'warning' : campaign.status === 'cancelled' ? 'danger' : 'neutral'}>{campaign.status}</Badge>
        <Badge>Agent {campaign.agent_id.slice(0, 8)}</Badge>
        {campaign.workflow_id && <Badge>Workflow {campaign.workflow_id.slice(0, 8)} · v{campaign.workflow_version_number || 'draft'}</Badge>}
        <span className="text-xs text-muted">{campaign.provider || 'Auto provider'} · Updated {formatDateTime(campaign.updated_at)}</span>
      </div>
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Recipients</p><p className="mt-1 text-xl font-bold text-ink">{recipients.length}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Pending</p><p className="mt-1 text-xl font-bold text-amber-700">{recipientStats.pending || 0}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Queued / attempted</p><p className="mt-1 text-xl font-bold text-sky-700">{recipients.filter((item) => item.attempt_count > 0).length}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Skipped / suppressed</p><p className="mt-1 text-xl font-bold text-rose-700">{(recipientStats.skipped || 0) + (recipientStats.suppressed || 0)}</p></div>
      </div>

      <div className="mb-5 grid gap-5 xl:grid-cols-2">
        <SectionCard title="Schedule & controls" description="Queues pending recipients against the agent's published version. Consent and suppression checks run at queue time." bodyClassName="space-y-3 p-5">
          {isDraft && (
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-48 flex-1 text-xs font-semibold text-ink-soft">
                Start time (optional; blank starts now)
                <input className="input mt-1" type="datetime-local" value={scheduleAt} onChange={(event) => setScheduleAt(event.target.value)} />
              </label>
              <button type="button" className="btn-primary" disabled={busyKey === 'schedule'} onClick={() => void scheduleCampaign()}><CalendarClock size={15} /> {busyKey === 'schedule' ? 'Scheduling…' : 'Schedule campaign'}</button>
            </div>
          )}
          {campaign.scheduled_start_at && <p className="text-xs text-muted">Scheduled start: {formatDateTime(campaign.scheduled_start_at)}{campaign.started_at ? ` · Started ${formatDateTime(campaign.started_at)}` : ''}</p>}
          {!isDraft && campaign.status !== 'paused' && campaign.status !== 'completed' && campaign.status !== 'cancelled' && (
            <button type="button" className="btn-secondary" disabled={busyKey === 'pause'} onClick={() => void pauseCampaign()}><Pause size={15} /> {busyKey === 'pause' ? 'Pausing…' : 'Pause campaign'}</button>
          )}
          {campaign.status === 'paused' && (
            <button type="button" className="btn-primary" disabled={busyKey === 'resume'} onClick={() => void resumeCampaign()}><Play size={15} /> {busyKey === 'resume' ? 'Resuming…' : 'Resume campaign'}</button>
          )}
          {campaign.status === 'draft' && <p className="text-xs text-muted">Add recipients first, confirm consent evidence, and ensure the selected agent and workflow are published. In production live calling also requires operator gates and approved provider runtime.</p>}
        </SectionCard>

        <SectionCard title="Campaign recipient actions" description="Only draft campaigns can receive new recipients." bodyClassName="flex flex-wrap gap-2 p-5">
          <button type="button" className="btn-primary" disabled={!isDraft} onClick={openAddModal}><Plus size={15} /> Add / import recipients</button>
          <Link to="/ai-calling/contacts" className="btn-secondary"><Users size={15} /> Contact directory</Link>
          <p className="w-full text-xs text-muted">Non-consented contacts and suppressed numbers are added as skipped/suppressed for audit visibility, never dialed.</p>
        </SectionCard>
      </div>

      <SectionCard
        title="Recipients"
        description="Recipient state updates as campaign calls are queued and completed."
        action={(
          <select className="input w-40" aria-label="Filter recipients by status" value={recipientStatusFilter} onChange={(event) => setRecipientStatusFilter(event.target.value)}>
            <option value="">All statuses</option>
            {['pending', 'queued', 'skipped', 'suppressed', 'completed', 'failed'].map((status) => <option key={status} value={status}>{status}</option>)}
          </select>
        )}
      >
        {!filteredRecipients.length ? (
          <InlineEmpty icon={Users} title="No recipients" description="Add existing contacts or bulk import phone numbers into this draft campaign." />
        ) : (
          <DataTable columns={['Recipient', 'Status', 'Attempts', 'Call', 'Latest issue', 'Added']}>
            {filteredRecipients.map((recipient) => (
              <tr key={recipient.id}>
                <td className="px-5 py-3">
                  <p className="font-semibold text-ink">{recipient.full_name || 'Unnamed recipient'}</p>
                  <p className="font-mono text-xs text-muted">{recipient.phone}</p>
                </td>
                <td className="px-5 py-3"><Badge tone={statusTone[recipient.status] || 'neutral'}>{recipient.status}</Badge></td>
                <td className="px-5 py-3 text-xs text-muted">{recipient.attempt_count}</td>
                <td className="px-5 py-3 text-xs">
                  {recipient.call_id ? <Link to={`/ai-calling/calls/${recipient.call_id}`} className="font-semibold text-primary hover:underline">Open call</Link> : <span className="text-muted">—</span>}
                </td>
                <td className="px-5 py-3 text-xs text-rose-700">{recipient.error_message || '—'}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDateTime(recipient.created_at)}</td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <Modal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add recipients"
        description="Select existing contacts or bulk-import CSV/pasted phone numbers. Append-only: existing recipients are skipped, never duplicated."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setAddOpen(false)}>Close</button>
            {addTab === 'existing' ? (
              <button type="button" className="btn-primary" disabled={Boolean(busyKey) || !selectedContactIds.length} onClick={() => void addSelectedContacts()}>
                {busyKey === 'add-existing' ? 'Adding…' : `Add ${selectedContactIds.length} selected`}
              </button>
            ) : (
              <button type="button" className="btn-primary" disabled={Boolean(busyKey) || !importPreview.contacts.length} onClick={() => void importRecipients()}>
                {busyKey === 'add-csv' ? 'Importing…' : `Add ${importPreview.contacts.length} contacts`}
              </button>
            )}
          </>
        )}
      >
        <div className="space-y-3">
          <div className="flex gap-1 rounded-xl bg-surface-2 p-1">
            {[['existing', 'Existing contacts'], ['csv', 'Bulk CSV / paste numbers']].map(([key, label]) => (
              <button key={key} type="button" className={`flex-1 rounded-lg px-3 py-2 text-xs font-semibold ${addTab === key ? 'bg-surface text-ink shadow-sm' : 'text-muted'}`} onClick={() => { setAddTab(key); setAddError(''); setAddResult(null) }}>{label}</button>
            ))}
          </div>
          {addResult && (
            <Notice tone="positive">
              Received {addResult.received}: created {addResult.created}, existing {addResult.skipped_existing}, suppressed {addResult.skipped_suppressed}, consent missing {addResult.skipped_consent}.
            </Notice>
          )}
          {addError && <RequestError>{addError}</RequestError>}

          {addTab === 'existing' && (
            <>
              <input className="input" placeholder="Search contacts by name, phone, company…" value={contactSearch} onChange={(event) => setContactSearch(event.target.value)} />
              <div className="max-h-72 divide-y divide-line overflow-auto rounded-xl border border-line">
                {!filteredContacts.length && <p className="p-4 text-sm text-muted">No contacts found. Use bulk import to add new contacts.</p>}
                {filteredContacts.map((contact) => (
                  <label key={contact.id} className="flex cursor-pointer items-center gap-3 p-3 text-sm hover:bg-surface-2">
                    <input
                      type="checkbox"
                      checked={selectedContactIds.includes(contact.id)}
                      onChange={(event) => setSelectedContactIds((current) => event.target.checked ? [...current, contact.id] : current.filter((id) => id !== contact.id))}
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block font-semibold text-ink">{contact.full_name || 'Unnamed contact'}</span>
                      <span className="block font-mono text-xs text-muted">{contact.phone}</span>
                    </span>
                    <Badge tone={contact.consent_status === 'consented' ? 'positive' : contact.consent_status === 'revoked' ? 'danger' : 'warning'}>{contact.consent_status}</Badge>
                  </label>
                ))}
              </div>
              <p className="text-xs text-muted">Consent must be “consented” with source and timestamp before dispatch; otherwise recipients are skipped with a reason.</p>
            </>
          )}

          {addTab === 'csv' && (
            <>
              <label className="block text-xs font-semibold text-ink-soft">
                Upload CSV or paste
                <input className="input mt-1" type="file" accept=".csv,text/csv,text/plain" onChange={async (event) => {
                  const file = event.target.files?.[0]
                  if (file) setImportText(await file.text())
                  event.target.value = ''
                }} />
              </label>
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="text-xs font-semibold text-ink-soft">
                  Default consent
                  <select className="input mt-1" value={importDefaults.consent_status} onChange={(event) => setImportDefaults((current) => ({ ...current, consent_status: event.target.value }))}>
                    <option value="unknown">Unknown</option>
                    <option value="consented">Consented</option>
                    <option value="revoked">Revoked</option>
                  </select>
                </label>
                <label className="text-xs font-semibold text-ink-soft">
                  Default consent source
                  <input className="input mt-1" placeholder="Required for consented" value={importDefaults.consent_source} onChange={(event) => setImportDefaults((current) => ({ ...current, consent_source: event.target.value }))} />
                </label>
                <label className="text-xs font-semibold text-ink-soft">
                  Default consent timestamp
                  <input className="input mt-1" type="datetime-local" value={importDefaults.consent_at} onChange={(event) => setImportDefaults((current) => ({ ...current, consent_at: event.target.value }))} />
                </label>
              </div>
              <textarea
                className="input min-h-36 font-mono text-xs"
                placeholder={'phone,full_name,email,consent_status,consent_source,consent_at\n+919876543210,Asha Rao,asha@example.com,consented,web_form,2026-01-15T10:00'}
                value={importText}
                onChange={(event) => setImportText(event.target.value)}
              />
              <p className="text-xs text-muted">Parsed {importPreview.contacts.length} valid contact{importPreview.contacts.length === 1 ? '' : 's'}; {importPreview.skipped} skipped. Columns: phone, full_name, email, company, timezone, language, consent_status, consent_source, consent_at, source.</p>
              {importPreview.errors.length > 0 && (
                <ul className="max-h-24 space-y-1 overflow-auto rounded-xl bg-amber-50 p-2 text-[11px] text-amber-900">
                  {importPreview.errors.slice(0, 12).map((item) => <li key={item}>{item}</li>)}
                </ul>
              )}
            </>
          )}
        </div>
      </Modal>

      <Modal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        title="Edit campaign settings"
        description="Only draft campaigns can be edited."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setEditOpen(false)}>Cancel</button>
            <button type="submit" form="edit-campaign-form" className="btn-primary" disabled={busyKey === 'edit'}>{busyKey === 'edit' ? 'Saving…' : 'Save changes'}</button>
          </>
        )}
      >
        <form id="edit-campaign-form" className="grid gap-3 sm:grid-cols-2" onSubmit={saveEdit}>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Campaign name
            <input className="input mt-1" required value={editForm.name} onChange={(event) => setEditForm((current) => ({ ...current, name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Description
            <textarea className="input mt-1 min-h-16" value={editForm.description} onChange={(event) => setEditForm((current) => ({ ...current, description: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Provider
            <input className="input mt-1" placeholder="sandbox / twilio" value={editForm.provider} onChange={(event) => setEditForm((current) => ({ ...current, provider: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            From number
            <input className="input mt-1" placeholder="+91..." value={editForm.from_number} onChange={(event) => setEditForm((current) => ({ ...current, from_number: event.target.value }))} />
          </label>
        </form>
      </Modal>
    </div>
  )
}
