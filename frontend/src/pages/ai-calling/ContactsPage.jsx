import { useCallback, useEffect, useMemo, useState } from 'react'
import { Plus, Search, Trash2, Upload, Users } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, parseContactsCsv } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const emptyContact = {
  full_name: '',
  phone: '',
  email: '',
  company: '',
  timezone: 'Asia/Kolkata',
  language: 'en',
  consent_status: 'unknown',
  consent_source: '',
  consent_at: '',
  source: '',
}

const consentTone = { consented: 'positive', revoked: 'danger', unknown: 'warning' }

export default function ContactsPage() {
  const [contacts, setContacts] = useState([])
  const [query, setQuery] = useState('')
  const [consentFilter, setConsentFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState('')
  const [editOpen, setEditOpen] = useState(false)
  const [editingId, setEditingId] = useState(null)
  const [form, setForm] = useState(emptyContact)
  const [formError, setFormError] = useState('')
  const [saving, setSaving] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importDefaults, setImportDefaults] = useState({ consent_status: 'unknown', consent_source: '', consent_at: '', timezone: 'Asia/Kolkata', language: 'en' })
  const [importing, setImporting] = useState(false)
  const [importPreview, setImportPreview] = useState({ contacts: [], skipped: 0, errors: [] })
  const [importResult, setImportResult] = useState(null)

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const params = {}
      if (query.trim()) params.q = query.trim()
      if (consentFilter) params.consent_status = consentFilter
      const response = await api.get('/ai-calling/contacts', { params })
      setContacts(response.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [consentFilter, query])

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 200)
    return () => window.clearTimeout(timer)
  }, [refresh])

  useEffect(() => {
    if (!importOpen) return
    setImportPreview(parseContactsCsv(importText, importDefaults))
  }, [importDefaults, importOpen, importText])

  const stats = useMemo(() => ({
    consented: contacts.filter((contact) => contact.consent_status === 'consented').length,
    revoked: contacts.filter((contact) => contact.consent_status === 'revoked').length,
  }), [contacts])

  const openCreate = () => {
    setEditingId(null)
    setForm(emptyContact)
    setFormError('')
    setEditOpen(true)
  }

  const openEdit = (contact) => {
    setEditingId(contact.id)
    setForm({
      full_name: contact.full_name || '',
      phone: contact.phone || '',
      email: contact.email || '',
      company: contact.company || '',
      timezone: contact.timezone || 'Asia/Kolkata',
      language: contact.language || 'en',
      consent_status: contact.consent_status || 'unknown',
      consent_source: contact.consent_source || '',
      consent_at: contact.consent_at ? String(contact.consent_at).slice(0, 16) : '',
      source: contact.source || '',
    })
    setFormError('')
    setEditOpen(true)
  }

  const contactPayload = () => {
    const payload = {
      full_name: form.full_name.trim(),
      phone: form.phone.replace(/[\s\-()]/g, ''),
      email: form.email.trim() || null,
      company: form.company.trim() || null,
      timezone: form.timezone.trim() || 'Asia/Kolkata',
      language: form.language.trim() || 'en',
      consent_status: form.consent_status,
      consent_source: form.consent_source.trim() || null,
      consent_at: form.consent_at ? new Date(form.consent_at).toISOString() : null,
      source: form.source.trim() || null,
    }
    if (form.consent_status === 'consented' && !payload.consent_source) {
      throw new Error('Consent source is required when consent status is consented.')
    }
    return payload
  }

  const saveContact = async (event) => {
    event.preventDefault()
    setFormError('')
    let payload
    try {
      payload = contactPayload()
    } catch (payloadError) {
      setFormError(payloadError.message)
      return
    }
    setSaving(true)
    try {
      if (editingId) await api.patch(`/ai-calling/contacts/${editingId}`, payload)
      else await api.post('/ai-calling/contacts', payload)
      setEditOpen(false)
      setNotice(editingId ? 'Contact updated.' : 'Contact created.')
      await refresh()
    } catch (requestError) {
      setFormError(apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const deleteContact = async (contact) => {
    if (!window.confirm(`Delete contact ${contact.phone}?`)) return
    setBusyId(contact.id)
    setError('')
    setNotice('')
    try {
      await api.delete(`/ai-calling/contacts/${contact.id}`)
      setNotice('Contact deleted.')
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  const loadFile = async (event) => {
    const file = event.target.files?.[0]
    if (!file) return
    setImportText(await file.text())
    event.target.value = ''
  }

  const runImport = async () => {
    setImporting(true)
    setFormError('')
    setImportResult(null)
    try {
      if (!importPreview.contacts.length) throw new Error('No valid contacts to import. Add a phone column and check row formats.')
      const invalidConsent = importPreview.contacts.find((contact) => (
        contact.consent_status === 'consented' && (!contact.consent_source || !contact.consent_at)
      ))
      if (invalidConsent) {
        throw new Error(`Consented contact ${invalidConsent.phone} needs both a consent source and consent timestamp. Set import defaults or add columns.`)
      }
      const response = await api.post('/ai-calling/contacts/import', { contacts: importPreview.contacts })
      setImportResult(response.data)
      setNotice(`Import complete: ${response.data.created} created, ${response.data.updated} updated, ${response.data.skipped} skipped.`)
      await refresh()
    } catch (requestError) {
      setFormError(apiErrorMessage(requestError))
    } finally {
      setImporting(false)
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="Calling contacts"
        description="Manage standalone contacts, consent evidence, opt-outs, and CSV imports for campaigns and CRM follow-ups."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={(
          <>
            <button type="button" className="btn-secondary" onClick={() => { setImportOpen(true); setFormError(''); setImportResult(null) }}><Upload size={15} /> Import CSV</button>
            <button type="button" className="btn-primary" onClick={openCreate}><Plus size={15} /> New contact</button>
          </>
        )}
      />
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-4 sm:grid-cols-3">
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Contacts shown</p><p className="mt-1 text-xl font-bold text-ink">{contacts.length}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Consented</p><p className="mt-1 text-xl font-bold text-emerald-700">{stats.consented}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Consent revoked</p><p className="mt-1 text-xl font-bold text-rose-700">{stats.revoked}</p></div>
      </div>

      <SectionCard
        title="Contact list"
        description="Consent state is enforced by campaign dispatch and suppression checks."
        action={(
          <div className="flex flex-wrap gap-2">
            <div className="relative w-52">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
              <input className="input pl-9" placeholder="Search name, phone, email…" value={query} onChange={(event) => setQuery(event.target.value)} />
            </div>
            <select className="input w-40" aria-label="Filter by consent" value={consentFilter} onChange={(event) => setConsentFilter(event.target.value)}>
              <option value="">All consent</option>
              <option value="consented">Consented</option>
              <option value="unknown">Unknown</option>
              <option value="revoked">Revoked</option>
            </select>
          </div>
        )}
      >
        {loading ? <p className="p-5 text-sm text-muted">Loading contacts…</p> : !contacts.length ? (
          <InlineEmpty icon={Users} title="No contacts found" description="Add a contact or import a CSV with a phone column." />
        ) : (
          <DataTable columns={['Contact', 'Phone', 'Consent', 'Source', 'Updated', 'Actions']}>
            {contacts.map((contact) => (
              <tr key={contact.id}>
                <td className="px-5 py-3">
                  <p className="font-semibold text-ink">{contact.full_name || 'Unnamed contact'}</p>
                  <p className="text-xs text-muted">{[contact.company, contact.email].filter(Boolean).join(' · ') || '—'}</p>
                </td>
                <td className="whitespace-nowrap px-5 py-3 font-mono text-xs text-ink-soft">{contact.phone}</td>
                <td className="px-5 py-3">
                  <Badge tone={consentTone[contact.consent_status] || 'neutral'}>{contact.consent_status}</Badge>
                  {contact.consent_source && <p className="mt-1 text-[11px] text-muted">{contact.consent_source}</p>}
                </td>
                <td className="px-5 py-3 text-xs text-muted">{contact.source || '—'}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDateTime(contact.updated_at)}</td>
                <td className="px-5 py-3">
                  <div className="flex gap-2">
                    <button type="button" className="btn-secondary" onClick={() => openEdit(contact)}>Edit</button>
                    <button type="button" className="btn-secondary text-rose-600" disabled={busyId === contact.id} onClick={() => void deleteContact(contact)}><Trash2 size={14} /></button>
                  </div>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <Modal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        title={editingId ? 'Edit contact' : 'New contact'}
        description="Store contact details and verifiable consent context for automated calling."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setEditOpen(false)}>Cancel</button>
            <button type="submit" form="contact-form" className="btn-primary" disabled={saving}>{saving ? 'Saving…' : 'Save contact'}</button>
          </>
        )}
      >
        <form id="contact-form" className="grid gap-3 sm:grid-cols-2" onSubmit={saveContact}>
          <label className="text-xs font-semibold text-ink-soft">
            Full name
            <input className="input mt-1" value={form.full_name} onChange={(event) => setForm((current) => ({ ...current, full_name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Phone (E.164)
            <input className="input mt-1" required placeholder="+91..." value={form.phone} onChange={(event) => setForm((current) => ({ ...current, phone: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Email
            <input className="input mt-1" type="email" value={form.email} onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Company
            <input className="input mt-1" value={form.company} onChange={(event) => setForm((current) => ({ ...current, company: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Timezone
            <input className="input mt-1" value={form.timezone} onChange={(event) => setForm((current) => ({ ...current, timezone: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Language
            <input className="input mt-1" value={form.language} onChange={(event) => setForm((current) => ({ ...current, language: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Consent status
            <select className="input mt-1" value={form.consent_status} onChange={(event) => setForm((current) => ({ ...current, consent_status: event.target.value }))}>
              <option value="unknown">Unknown</option>
              <option value="consented">Consented</option>
              <option value="revoked">Revoked</option>
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Consent source
            <input className="input mt-1" placeholder="Web form, contract, etc." value={form.consent_source} onChange={(event) => setForm((current) => ({ ...current, consent_source: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Consent at
            <input className="input mt-1" type="datetime-local" value={form.consent_at} onChange={(event) => setForm((current) => ({ ...current, consent_at: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Source
            <input className="input mt-1" placeholder="manual, csv_import, CRM" value={form.source} onChange={(event) => setForm((current) => ({ ...current, source: event.target.value }))} />
          </label>
          {formError && <p role="alert" className="text-xs font-semibold text-rose-700 sm:col-span-2">{formError}</p>}
        </form>
      </Modal>

      <Modal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Import contacts from CSV"
        description="Paste CSV or upload a file. Supported columns: phone, full_name, email, company, timezone, language, consent_status, consent_source, consent_at, source."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setImportOpen(false)}>Close</button>
            <button type="button" className="btn-primary" disabled={importing || !importPreview.contacts.length} onClick={() => void runImport()}>
              {importing ? 'Importing…' : `Import ${importPreview.contacts.length} contacts`}
            </button>
          </>
        )}
      >
        <div className="space-y-3">
          <label className="block text-xs font-semibold text-ink-soft">
            CSV file
            <input className="input mt-1" type="file" accept=".csv,text/csv,text/plain" onChange={(event) => void loadFile(event)} />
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
              <input className="input mt-1" value={importDefaults.consent_source} onChange={(event) => setImportDefaults((current) => ({ ...current, consent_source: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Default consent timestamp
              <input className="input mt-1" type="datetime-local" value={importDefaults.consent_at} onChange={(event) => setImportDefaults((current) => ({ ...current, consent_at: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Default timezone
              <input className="input mt-1" value={importDefaults.timezone} onChange={(event) => setImportDefaults((current) => ({ ...current, timezone: event.target.value }))} />
            </label>
          </div>
          <label className="text-xs font-semibold text-ink-soft">
            Default language
            <input className="input mt-1" value={importDefaults.language} onChange={(event) => setImportDefaults((current) => ({ ...current, language: event.target.value }))} />
          </label>
          <label className="block text-xs font-semibold text-ink-soft">
            CSV content
            <textarea className="input mt-1 min-h-36 font-mono text-xs" placeholder={'phone,full_name,email,consent_status,consent_source\n+919876543210,Asha Rao,asha@example.com,consented,web_form'} value={importText} onChange={(event) => setImportText(event.target.value)} />
          </label>
          <p className="text-xs text-muted">Preview: {importPreview.contacts.length} valid, {importPreview.skipped} skipped.</p>
          {importPreview.errors.length > 0 && (
            <ul className="max-h-28 space-y-1 overflow-auto rounded-xl bg-amber-50 p-3 text-[11px] text-amber-900">
              {importPreview.errors.slice(0, 20).map((item) => <li key={item}>{item}</li>)}
            </ul>
          )}
          {importResult && (
            <Notice tone="positive">Received {importResult.received}, created {importResult.created}, updated {importResult.updated}, skipped {importResult.skipped}.</Notice>
          )}
          {formError && <RequestError>{formError}</RequestError>}
        </div>
      </Modal>
    </div>
  )
}
