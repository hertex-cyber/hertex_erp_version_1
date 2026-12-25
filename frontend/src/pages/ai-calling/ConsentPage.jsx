import { useCallback, useEffect, useMemo, useState } from 'react'
import { Plus, Search, ShieldCheck, Trash2 } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const REASONS = ['manual', 'opt_out', 'do_not_call', 'complaint', 'wrong_number']

export default function ConsentPage() {
  const [suppressions, setSuppressions] = useState([])
  const [compliance, setCompliance] = useState({ confidence_threshold: 0.8, transcript_retention_days: 30 })
  const [complianceDraft, setComplianceDraft] = useState({ confidence_threshold: 0.8, transcript_retention_days: 30 })
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [search, setSearch] = useState('')
  const [checkPhone, setCheckPhone] = useState('')
  const [checkResult, setCheckResult] = useState(null)
  const [checkError, setCheckError] = useState('')
  const [addOpen, setAddOpen] = useState(false)
  const [addError, setAddError] = useState('')
  const [addForm, setAddForm] = useState({ phone: '', reason: 'manual', source: '', notes: '' })
  const [purgeResult, setPurgeResult] = useState(null)

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const [suppressionResponse, complianceResponse] = await Promise.all([
        api.get('/ai-calling/suppressions', { params: { limit: 500 } }),
        api.get('/ai-calling/settings/compliance'),
      ])
      setSuppressions(suppressionResponse.data)
      setCompliance(complianceResponse.data)
      setComplianceDraft({
        confidence_threshold: complianceResponse.data.confidence_threshold,
        transcript_retention_days: complianceResponse.data.transcript_retention_days,
      })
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
    const needle = search.trim().toLowerCase()
    if (!needle) return suppressions
    return suppressions.filter((item) => [item.phone, item.reason, item.source, item.notes].some((value) => String(value || '').toLowerCase().includes(needle)))
  }, [search, suppressions])

  const openAdd = () => {
    setAddForm({ phone: '', reason: 'manual', source: '', notes: '' })
    setAddError('')
    setAddOpen(true)
  }

  const addSuppression = async (event) => {
    event.preventDefault()
    setAddError('')
    setBusyKey('add')
    try {
      await api.post('/ai-calling/suppressions', {
        phone: addForm.phone.replace(/[\s\-()]/g, ''),
        reason: addForm.reason,
        source: addForm.source.trim() || null,
        notes: addForm.notes.trim() || null,
      })
      setAddOpen(false)
      setNotice('Phone number added to suppression list.')
      await refresh()
    } catch (requestError) {
      setAddError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const deleteSuppression = async (item) => {
    if (!window.confirm(`Remove suppression for ${item.phone}? Future calls may be allowed if consent and other checks pass.`)) return
    setBusyKey(`delete-${item.id}`)
    setNotice('')
    setError('')
    try {
      await api.delete(`/ai-calling/suppressions/${item.id}`)
      setNotice(`Suppression removed for ${item.phone}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const checkSuppression = async (event) => {
    event.preventDefault()
    setCheckError('')
    setCheckResult(null)
    setBusyKey('check')
    try {
      const response = await api.get('/ai-calling/suppressions/check', { params: { phone: checkPhone.replace(/[\s\-()]/g, '') } })
      setCheckResult(response.data)
    } catch (requestError) {
      setCheckError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const saveCompliance = async (event) => {
    event.preventDefault()
    setBusyKey('compliance')
    setNotice('')
    setError('')
    try {
      const response = await api.put('/ai-calling/settings/compliance', {
        confidence_threshold: Number(complianceDraft.confidence_threshold),
        transcript_retention_days: Number(complianceDraft.transcript_retention_days),
      })
      setCompliance(response.data)
      setComplianceDraft({
        confidence_threshold: response.data.confidence_threshold,
        transcript_retention_days: response.data.transcript_retention_days,
      })
      setNotice('Compliance and retention settings saved.')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const purgeRetention = async () => {
    if (!window.confirm(`Purge transcripts and assessments older than ${complianceDraft.transcript_retention_days} days? This cannot be undone.`)) return
    setBusyKey('purge')
    setNotice('')
    setError('')
    setPurgeResult(null)
    try {
      const response = await api.post('/ai-calling/retention/purge', {})
      setPurgeResult(response.data)
      setNotice(`Retention purge completed: ${response.data.calls_affected} calls affected, ${response.data.segments_deleted} transcript segments and ${response.data.assessments_deleted} assessments deleted.`)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const dirty = Number(complianceDraft.confidence_threshold) !== Number(compliance.confidence_threshold)
    || Number(complianceDraft.transcript_retention_days) !== Number(compliance.transcript_retention_days)

  return (
    <div>
      <CallingPageHeader
        title="Consent & suppression"
        description="Maintain do-not-call records, inspect suppression checks, configure assessment confidence thresholds, and enforce transcript retention."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      {loading && <p className="mb-4 text-sm text-muted">Loading consent controls…</p>}
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-5 xl:grid-cols-2">
        <SectionCard title="Suppression lookup" description="Check any destination before dialing. Phone must match E.164 format or include country code." bodyClassName="p-5">
          <form className="flex flex-wrap items-end gap-2" onSubmit={checkSuppression}>
            <label className="min-w-52 flex-1 text-xs font-semibold text-ink-soft">
              Phone number
              <input className="input mt-1" required placeholder="+919876543210" value={checkPhone} onChange={(event) => setCheckPhone(event.target.value)} />
            </label>
            <button type="submit" className="btn-secondary" disabled={busyKey === 'check' || !checkPhone.trim()}><Search size={14} /> {busyKey === 'check' ? 'Checking…' : 'Check number'}</button>
          </form>
          {checkError && <div className="mt-3"><RequestError>{checkError}</RequestError></div>}
          {checkResult && (
            <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl bg-surface-2 p-3 text-xs">
              <Badge tone={checkResult.suppressed ? 'danger' : 'positive'}>{checkResult.suppressed ? 'Suppressed' : 'Allowed'}</Badge>
              <span className="font-mono text-ink-soft">{checkResult.phone}</span>
              {checkResult.suppressed && <span className="text-muted">Reason: {checkResult.reason}{checkResult.suppression_id ? ` · ID ${checkResult.suppression_id.slice(0, 8)}` : ''}</span>}
            </div>
          )}
        </SectionCard>

        <SectionCard title="Assessment confidence & retention" description="Applies to transcript processing, low-confidence flags, and retention purge." bodyClassName="p-5">
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveCompliance}>
            <label className="text-xs font-semibold text-ink-soft">
              Confidence threshold (0–1)
              <input className="input mt-1" type="number" min="0" max="1" step="0.01" value={complianceDraft.confidence_threshold} onChange={(event) => setComplianceDraft((current) => ({ ...current, confidence_threshold: event.target.value }))} />
              <span className="mt-1 block text-[11px] font-normal text-muted">Assessments below this confidence are flagged `low_confidence`.</span>
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Transcript retention days
              <input className="input mt-1" type="number" min="1" max="3650" value={complianceDraft.transcript_retention_days} onChange={(event) => setComplianceDraft((current) => ({ ...current, transcript_retention_days: event.target.value }))} />
              <span className="mt-1 block text-[11px] font-normal text-muted">Retention cutoff used when purging old transcript and assessment data.</span>
            </label>
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <button type="submit" className="btn-primary" disabled={!dirty || busyKey === 'compliance'}>{busyKey === 'compliance' ? 'Saving…' : 'Save compliance settings'}</button>
              <button type="button" className="btn-secondary text-rose-600" disabled={Boolean(busyKey)} onClick={() => void purgeRetention()}>{busyKey === 'purge' ? 'Purging…' : 'Run retention purge'}</button>
            </div>
            {purgeResult && (
              <p className="text-xs text-muted sm:col-span-2">
                Last purge: cutoff {formatDateTime(purgeResult.cutoff)} · calls {purgeResult.calls_affected} · transcript segments {purgeResult.segments_deleted} · assessments {purgeResult.assessments_deleted}.
              </p>
            )}
          </form>
        </SectionCard>
      </div>

      <SectionCard
        title="Suppression list"
        description="Suppressed numbers are blocked from campaigns and direct calls regardless of consent status."
        action={(
          <div className="flex flex-wrap gap-2">
            <div className="relative w-52">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
              <input className="input pl-9" placeholder="Search suppressions…" value={search} onChange={(event) => setSearch(event.target.value)} />
            </div>
            <button type="button" className="btn-primary" onClick={openAdd}><Plus size={14} /> Add suppression</button>
          </div>
        )}
      >
        {!filtered.length ? <InlineEmpty icon={ShieldCheck} title="No suppressed numbers" description="Add opt-outs, complaints, wrong numbers, or manual do-not-call records here." /> : (
          <DataTable columns={['Phone', 'Reason', 'Source', 'Notes', 'Created', 'Actions']}>
            {filtered.map((item) => (
              <tr key={item.id}>
                <td className="px-5 py-3 font-mono text-xs font-semibold text-ink">{item.phone}</td>
                <td className="px-5 py-3"><Badge tone="danger">{item.reason}</Badge></td>
                <td className="px-5 py-3 text-xs text-muted">{item.source || '—'}</td>
                <td className="max-w-xs px-5 py-3 text-xs text-muted">{item.notes || '—'}</td>
                <td className="whitespace-nowrap px-5 py-3 text-xs text-muted">{formatDateTime(item.created_at)}</td>
                <td className="px-5 py-3">
                  <button type="button" className="btn-secondary text-rose-600" disabled={busyKey === `delete-${item.id}`} onClick={() => void deleteSuppression(item)}><Trash2 size={14} /></button>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <Modal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add suppressed number"
        description="Suppression blocks campaigns and direct calls immediately. It does not replace consent evidence requirements."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setAddOpen(false)}>Cancel</button>
            <button type="submit" form="add-suppression-form" className="btn-primary" disabled={busyKey === 'add'}>{busyKey === 'add' ? 'Adding…' : 'Add suppression'}</button>
          </>
        )}
      >
        <form id="add-suppression-form" className="grid gap-3 sm:grid-cols-2" onSubmit={addSuppression}>
          <label className="text-xs font-semibold text-ink-soft">
            Phone number (E.164)
            <input className="input mt-1" required placeholder="+919876543210" value={addForm.phone} onChange={(event) => setAddForm((current) => ({ ...current, phone: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Reason
            <select className="input mt-1" value={addForm.reason} onChange={(event) => setAddForm((current) => ({ ...current, reason: event.target.value }))}>
              {REASONS.map((reason) => <option key={reason} value={reason}>{reason}</option>)}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Source
            <input className="input mt-1" placeholder="Customer request, CRM, etc." value={addForm.source} onChange={(event) => setAddForm((current) => ({ ...current, source: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Notes
            <textarea className="input mt-1 min-h-16" value={addForm.notes} onChange={(event) => setAddForm((current) => ({ ...current, notes: event.target.value }))} />
          </label>
          {addError && <p role="alert" className="text-xs font-semibold text-rose-700 sm:col-span-2">{addError}</p>}
        </form>
      </Modal>
    </div>
  )
}
