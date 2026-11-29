import { useCallback, useEffect, useMemo, useState } from 'react'
import { Database, RefreshCw, ShieldCheck } from 'lucide-react'
import {
  Badge,
  EmptyState,
  Modal,
  PageHeader,
  SectionCard,
  Spinner,
} from '../../components/ui'
import { api, apiBaseUrl, apiErrorMessage } from '../../lib/api'
import { dateTimeLabel, titleCase } from '../../lib/format'
import { useAuth } from '../../store/auth'
import { toast } from '../../store/toast'

const TEST_RESULTS_KEY = 'hertex.external-integration-tests'

const ENTERPRISE_OPERATIONS = {
  zoho_books: [
    { value: 'contacts', label: 'Customers and contacts' },
    { value: 'invoices', label: 'Invoices' },
  ],
  zoho_inventory: [
    { value: 'items', label: 'Items' },
    { value: 'sales_orders', label: 'Sales orders' },
  ],
  sap_s4hana: [
    { value: 'business_partners', label: 'Business partners' },
    { value: 'accounting_documents', label: 'Accounting documents' },
    { value: 'billing_documents', label: 'Billing documents' },
  ],
}

const WEBHOOK_PATHS = {
  zoho_books: '/integrations/zoho/webhook',
  zoho_inventory: '/integrations/zoho/inventory/webhook',
  sap_s4hana: '/integrations/sap/webhook',
}

function readTestResults() {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.sessionStorage.getItem(TEST_RESULTS_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

export default function ExternalIntegrationsPage() {
  const can = useAuth((state) => state.can)
  const canRead = can('integrations.channel.manage') || can('settings.setting.read')
  const canWrite = can('integrations.channel.manage') || can('system.settings.manage')
  const [providers, setProviders] = useState([])
  const [selected, setSelected] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [testResults, setTestResults] = useState(readTestResults)
  const [testing, setTesting] = useState('')
  const [busyField, setBusyField] = useState('')
  const [editor, setEditor] = useState(null)
  const [secretValue, setSecretValue] = useState('')
  const [reason, setReason] = useState('')
  const [windowHours, setWindowHours] = useState(72)
  const [editorError, setEditorError] = useState('')
  const [saving, setSaving] = useState(false)
  const canSync = canWrite || can('integrations.enterprise.sync')
  const [operation, setOperation] = useState('')
  const [syncing, setSyncing] = useState(false)
  const [syncResult, setSyncResult] = useState(null)
  const [runs, setRuns] = useState([])
  const [records, setRecords] = useState([])
  const [reconciliation, setReconciliation] = useState({ items: [], total_records: 0 })

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [providersResponse, runsResponse, recordsResponse, reconciliationResponse] =
        await Promise.all([
          api.get('/integrations/external/providers'),
          api.get('/integrations/enterprise/sync-runs'),
          api.get('/integrations/enterprise/records'),
          api.get('/integrations/enterprise/reconciliation'),
        ])
      const items = Array.isArray(providersResponse.data) ? providersResponse.data : []
      setProviders(items)
      setSelected((current) =>
        items.some((item) => item.provider === current)
          ? current
          : items[0]?.provider ?? '',
      )
      setRuns(Array.isArray(runsResponse.data) ? runsResponse.data : [])
      setRecords(Array.isArray(recordsResponse.data) ? recordsResponse.data : [])
      setReconciliation(
        reconciliationResponse.data ?? { items: [], total_records: 0 },
      )
    } catch (requestError) {
      setError(apiErrorMessage(requestError, 'Could not load external providers.'))
      setProviders([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (canRead) load()
  }, [canRead, load])

  useEffect(() => {
    if (typeof window === 'undefined') return
    try {
      window.sessionStorage.setItem(TEST_RESULTS_KEY, JSON.stringify(testResults))
    } catch {
      return undefined
    }
    return undefined
  }, [testResults])

  const selectedProvider = useMemo(
    () => providers.find((provider) => provider.provider === selected) ?? null,
    [providers, selected],
  )

  const availableOperations = ENTERPRISE_OPERATIONS[selected] ?? []
  const webhookPath = WEBHOOK_PATHS[selected]
  const webhookUrl = !webhookPath
    ? ''
    : apiBaseUrl.startsWith('http')
      ? `${apiBaseUrl}${webhookPath}`
      : `${typeof window === 'undefined' ? '' : window.location.origin}${apiBaseUrl}${webhookPath}`

  useEffect(() => {
    setOperation(availableOperations[0]?.value ?? '')
  }, [selected])

  const runEnterpriseSync = async () => {
    if (!selectedProvider || !operation) return
    setSyncing(true)
    try {
      const { data } = await api.post('/integrations/enterprise/sync', {
        provider: selectedProvider.provider,
        operation,
        max_records: 100,
      })
      setSyncResult(data)
      toast.success('Sync completed', `${data.records_processed} records processed.`)
      await load()
    } catch (requestError) {
      toast.error('Could not run sync', apiErrorMessage(requestError))
    } finally {
      setSyncing(false)
    }
  }

  const applyCredential = (providerKey, credential) => {
    setProviders((current) =>
      current.map((provider) => {
        if (provider.provider !== providerKey) return provider
        const credentials = (provider.credentials ?? []).map((item) =>
          item.field === credential.field ? { ...item, ...credential } : item,
        )
        const configuredFields = credentials
          .filter((item) => item.configured)
          .map((item) => item.field)
        const missingFields = (provider.required_fields ?? []).filter(
          (field) => !configuredFields.includes(field),
        )
        return {
          ...provider,
          credentials,
          configured_fields: configuredFields,
          missing_fields: missingFields,
          is_configured: missingFields.length === 0,
        }
      }),
    )
  }

  const openEditor = (mode, field) => {
    setEditor({ mode, field })
    setSecretValue('')
    setReason('')
    setWindowHours(72)
    setEditorError('')
  }

  const closeEditor = () => {
    if (saving) return
    setEditor(null)
    setSecretValue('')
    setReason('')
    setEditorError('')
  }

  const saveCredential = async (event) => {
    event.preventDefault()
    if (!editor || !selectedProvider || !secretValue.trim()) return
    const hours = Number(windowHours)
    if (editor.mode === 'rotate' && (!Number.isInteger(hours) || hours < 1 || hours > 720)) {
      setEditorError('Rotation window must be between 1 and 720 hours.')
      return
    }
    setSaving(true)
    setEditorError('')
    try {
      if (editor.mode === 'set') {
        const payload = {
          credentials: { [editor.field]: secretValue },
          ...(reason.trim() ? { reason: reason.trim() } : {}),
        }
        const { data } = await api.put(
          `/integrations/external/providers/${selectedProvider.provider}/credentials`,
          payload,
        )
        setProviders((current) =>
          current.map((provider) => (provider.provider === data.provider ? data : provider)),
        )
        toast.success('Credential saved', `${titleCase(editor.field)} is stored as a masked secret.`)
      } else {
        const { data } = await api.post(
          `/integrations/external/providers/${selectedProvider.provider}/credentials/${editor.field}/rotate`,
          { value: secretValue, window_hours: hours },
        )
        applyCredential(selectedProvider.provider, data)
        toast.success(
          'Rotation started',
          `The previous value remains valid until ${dateTimeLabel(data.rotation_ends_at)}.`,
        )
      }
      setEditor(null)
      setSecretValue('')
      setReason('')
    } catch (requestError) {
      setEditorError(apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const mutateCredential = async (field, action) => {
    if (!selectedProvider) return
    setBusyField(`${field}:${action}`)
    try {
      const endpoint =
        action === 'commit'
          ? `/integrations/external/providers/${selectedProvider.provider}/credentials/${field}/commit`
          : `/integrations/external/providers/${selectedProvider.provider}/credentials/${field}/rollback`
      const { data } = await api.post(endpoint)
      applyCredential(selectedProvider.provider, data)
      if (action === 'commit') {
        toast.success('Rotation committed', `${titleCase(field)} is active on the new value.`)
      } else {
        toast.success('Rotation rolled back', `${titleCase(field)} is active on the previous value.`)
      }
    } catch (requestError) {
      toast.error(`Could not ${action} credential`, apiErrorMessage(requestError))
    } finally {
      setBusyField('')
    }
  }

  const runConnectionTest = async (provider) => {
    setTesting(provider.provider)
    try {
      const { data } = await api.post(
        `/integrations/external/providers/${provider.provider}/test-connection`,
      )
      const result = { ...data, checked_at: new Date().toISOString() }
      setTestResults((current) => ({ ...current, [provider.provider]: result }))
      if (data.status === 'degraded_simulated') {
        toast.error('Connection check degraded', data.detail)
      } else {
        toast.success('Connection check complete', data.detail)
      }
    } catch (requestError) {
      toast.error('Could not test connection', apiErrorMessage(requestError))
    } finally {
      setTesting('')
    }
  }

  if (!canRead) {
    return (
      <>
        <PageHeader
          eyebrow="Finance · Integrations"
          title="External integrations"
          description="Manage credentials for external tax, banking, payment and OCR providers."
        />
        <EmptyState
          icon={ShieldCheck}
          title="No integration access"
          description="Ask an administrator for integration channel or settings read access."
        />
      </>
    )
  }

  return (
    <>
      <PageHeader
        eyebrow="Finance · Integrations"
        title="External integrations"
        description="Store provider credentials as encrypted secrets, rotate them with a dual-control window, and verify connectivity."
        actions={
          <button type="button" className="btn-secondary" onClick={load} disabled={loading}>
            <RefreshCw size={15} /> Refresh
          </button>
        }
      />

      <div className="mb-5 flex items-start gap-3 rounded-2xl border border-primary/20 bg-primary-soft/50 p-4 text-sm text-ink-soft">
        <ShieldCheck className="mt-0.5 shrink-0 text-primary" size={18} />
        <p>
          Credentials are write-only. After saving, the API returns masks and key metadata only;
          secret values cannot be read back.{' '}
          {selectedProvider?.live_calls_enabled
            ? 'Connection checks and syncs use the configured provider endpoints over HTTPS.'
            : 'Connection checks and syncs are simulated; no external calls are made.'}
        </p>
      </div>

      {error && (
        <div className="card mb-5 flex items-start gap-3 p-5 text-sm text-rose-700">
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="card flex min-h-64 items-center justify-center gap-3 text-sm text-muted">
          <Spinner /> Loading external providers…
        </div>
      ) : (
        <div className="grid gap-5 xl:grid-cols-[minmax(0,0.85fr)_minmax(0,1.4fr)]">
          <SectionCard
            title="Providers"
            description={`${providers.length} external integrations available for this tenant.`}
          >
            <div className="divide-y divide-line">
              {providers.map((provider) => {
                const last = testResults[provider.provider]
                const active = provider.provider === selected
                return (
                  <button
                    key={provider.provider}
                    type="button"
                    onClick={() => setSelected(provider.provider)}
                    className={`block w-full px-5 py-4 text-left transition ${
                      active ? 'bg-primary-soft/60' : 'hover:bg-surface-2/60'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold text-ink">{provider.label}</p>
                        <p className="mt-1 text-xs text-muted">
                          {provider.provider} ·{' '}
                          {(provider.configured_fields ?? []).length}/
                          {(provider.required_fields ?? []).length} fields configured
                        </p>
                      </div>
                      <Badge>{provider.is_configured ? 'configured' : 'incomplete'}</Badge>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-muted">
                      <span>Last test:</span>
                      {last ? (
                        <>
                          <Badge>{last.status}</Badge>
                          <span>{dateTimeLabel(last.checked_at)}</span>
                        </>
                      ) : (
                        <span>not run yet</span>
                      )}
                    </div>
                  </button>
                )
              })}
              {!providers.length && (
                <p className="px-5 py-8 text-sm text-muted">No external providers are registered.</p>
              )}
            </div>
          </SectionCard>

          {selectedProvider && (
            <SectionCard
              title={`${selectedProvider.label} credentials`}
              description="Masks, key versions and rotation state are safe to review; values are never returned."
              action={
                canWrite && (
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={() => runConnectionTest(selectedProvider)}
                    disabled={Boolean(testing)}
                  >
                    {testing === selectedProvider.provider ? 'Testing…' : 'Test connection'}
                  </button>
                )
              }
            >
              <div className="divide-y divide-line">
                {(selectedProvider.credentials ?? []).map((credential) => (
                  <div key={credential.field} className="px-5 py-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold text-ink">{titleCase(credential.field)}</p>
                        <p className="mt-0.5 font-mono text-[11px] text-muted">{credential.key}</p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge>{credential.configured ? 'configured' : 'missing'}</Badge>
                        <Badge>{credential.status}</Badge>
                      </div>
                    </div>
                    <div className="mt-2 grid gap-1 text-xs text-muted">
                      <span>
                        Mask:{' '}
                        <span className="font-mono text-ink-soft">{credential.mask || '—'}</span>
                      </span>
                      <span>
                        Version {credential.key_version ?? 1} · {credential.algo} · Rotated{' '}
                        {dateTimeLabel(credential.rotated_at)} · Window ends{' '}
                        {dateTimeLabel(credential.rotation_ends_at)} · Last used{' '}
                        {dateTimeLabel(credential.last_used_at)}
                      </span>
                    </div>
                    {canWrite && (
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button
                          type="button"
                          className="btn-secondary py-1.5 text-xs"
                          onClick={() => openEditor('set', credential.field)}
                        >
                          Set value
                        </button>
                        <button
                          type="button"
                          className="btn-secondary py-1.5 text-xs"
                          onClick={() => openEditor('rotate', credential.field)}
                          disabled={!credential.configured}
                        >
                          Rotate
                        </button>
                        <button
                          type="button"
                          className="btn-secondary py-1.5 text-xs"
                          onClick={() => mutateCredential(credential.field, 'commit')}
                          disabled={credential.status !== 'pending' || Boolean(busyField)}
                        >
                          {busyField === `${credential.field}:commit` ? 'Committing…' : 'Commit'}
                        </button>
                        <button
                          type="button"
                          className="btn-secondary py-1.5 text-xs"
                          onClick={() => mutateCredential(credential.field, 'rollback')}
                          disabled={credential.status !== 'pending' || Boolean(busyField)}
                        >
                          {busyField === `${credential.field}:rollback` ? 'Rolling back…' : 'Rollback'}
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
              {testResults[selectedProvider.provider] && (
                <div className="border-t border-line bg-surface-2/50 px-5 py-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-xs font-bold uppercase tracking-wider text-muted">
                      Last test result
                    </p>
                    <Badge>{testResults[selectedProvider.provider].status}</Badge>
                    <span className="text-[11px] text-muted">
                      {dateTimeLabel(testResults[selectedProvider.provider].checked_at)}
                    </span>
                  </div>
                  <p className="mt-2 text-xs text-ink-soft">
                    {testResults[selectedProvider.provider].detail}
                  </p>
                  <p className="mt-1 text-[11px] text-muted">
                    Checked fields:{' '}
                    {(testResults[selectedProvider.provider].checked_fields ?? []).join(', ') || '—'}
                  </p>
                </div>
              )}
            </SectionCard>
          )}
        </div>
      )}

      {canRead && (
        <SectionCard
          title="Enterprise sync & reconciliation"
          description="Run safe Zoho and SAP reads, inspect idempotent run history and configure signed webhook delivery."
          action={
            canSync && (
              <button
                type="button"
                className="btn-primary"
                onClick={runEnterpriseSync}
                disabled={!selectedProvider || !operation || syncing}
              >
                {syncing ? 'Syncing…' : 'Run sync'}
              </button>
            )
          }
        >
          <div className="grid gap-5 p-5 lg:grid-cols-2">
            <div className="space-y-4">
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-muted">
                  Sync operation
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <Badge>{selectedProvider?.label ?? 'No provider selected'}</Badge>
                  <Badge>
                    {selectedProvider?.live_calls_enabled ? 'live calls' : 'simulated'}
                  </Badge>
                  <Badge>
                    {selectedProvider?.is_configured ? 'credentials ready' : 'credentials incomplete'}
                  </Badge>
                </div>
              </div>
              <label className="form-label">
                Operation
                <select
                  className="input mt-1.5"
                  value={operation}
                  onChange={(event) => setOperation(event.target.value)}
                  disabled={!availableOperations.length}
                >
                  {availableOperations.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="rounded-xl border border-line bg-surface-2/40 p-4">
                <p className="flex items-center gap-2 text-sm font-semibold text-ink">
                  <Database size={15} /> Webhook endpoint
                </p>
                <p className="mt-2 break-all font-mono text-[11px] text-ink-soft">
                  {webhookUrl || 'Select a Zoho or SAP provider'}
                </p>
                <p className="mt-2 text-xs text-muted">
                  {selected === 'sap_s4hana'
                    ? 'Send X-Hertex-Timestamp and X-Hertex-Signature: HMAC-SHA256 of the raw body with the webhook secret.'
                    : 'Configure X-Hertex-Webhook-Token with the webhook secret in Zoho workflow rules.'}
                </p>
              </div>
              {syncResult && (
                <div className="rounded-xl border border-primary/20 bg-primary-soft/40 p-4 text-xs text-ink-soft">
                  <p className="font-semibold text-ink">Last sync</p>
                  <p className="mt-1">
                    {syncResult.status} · {syncResult.records_processed} processed ·{' '}
                    {syncResult.records_created} created · {syncResult.records_updated} updated
                  </p>
                  <p className="mt-1 font-mono text-[11px]">{syncResult.idempotency_key}</p>
                </div>
              )}
            </div>
            <div className="space-y-4">
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-muted">
                  Reconciliation
                </p>
                <p className="mt-1 text-2xl font-semibold text-ink">
                  {reconciliation.total_records ?? 0} records
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {(reconciliation.items ?? []).map((item) => (
                    <Badge key={`${item.provider}:${item.external_type}:${item.status}`}>
                      {item.provider} · {item.external_type} · {item.status} · {item.count}
                    </Badge>
                  ))}
                </div>
              </div>
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-muted">
                  Recent runs
                </p>
                <div className="mt-2 divide-y divide-line rounded-xl border border-line">
                  {runs.slice(0, 5).map((run) => (
                    <div key={run.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                      <span className="text-xs text-ink-soft">
                        {run.provider} · {run.operation}
                      </span>
                      <div className="flex items-center gap-2">
                        <Badge>{run.status}</Badge>
                        <span className="text-[11px] text-muted">
                          {dateTimeLabel(run.started_at)}
                        </span>
                      </div>
                    </div>
                  ))}
                  {!runs.length && (
                    <p className="px-4 py-4 text-xs text-muted">No sync runs yet.</p>
                  )}
                </div>
              </div>
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-muted">
                  Recent external records
                </p>
                <div className="mt-2 divide-y divide-line rounded-xl border border-line">
                  {records.slice(0, 5).map((record) => (
                    <div key={record.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                      <span className="truncate text-xs text-ink-soft">
                        {record.provider} · {record.external_type} · {record.external_id}
                      </span>
                      <Badge>{record.status}</Badge>
                    </div>
                  ))}
                  {!records.length && (
                    <p className="px-4 py-4 text-xs text-muted">No reconciled records yet.</p>
                  )}
                </div>
              </div>
            </div>
          </div>
        </SectionCard>
      )}

      <Modal
        open={Boolean(editor)}
        onClose={closeEditor}
        title={editor?.mode === 'rotate' ? 'Rotate credential' : 'Set credential'}
        description={
          editor
            ? `${selectedProvider?.label ?? ''} · ${titleCase(editor.field)}`
            : ''
        }
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={closeEditor} disabled={saving}>
              Cancel
            </button>
            <button
              type="submit"
              form="external-credential-form"
              className="btn-primary"
              disabled={saving || !secretValue.trim()}
            >
              {saving ? 'Saving…' : editor?.mode === 'rotate' ? 'Start rotation' : 'Save credential'}
            </button>
          </>
        }
      >
        <form id="external-credential-form" onSubmit={saveCredential} className="grid gap-4">
          <label className="form-label">
            {editor?.mode === 'rotate' ? 'Replacement value' : 'Secret value'}
            <input
              className="input mt-1.5"
              type="password"
              autoComplete="new-password"
              required
              value={secretValue}
              onChange={(event) => setSecretValue(event.target.value)}
            />
          </label>
          {editor?.mode === 'rotate' ? (
            <label className="form-label">
              Overlap window (hours)
              <input
                className="input mt-1.5"
                type="number"
                min={1}
                max={720}
                value={windowHours}
                onChange={(event) => setWindowHours(event.target.value)}
              />
            </label>
          ) : (
            <label className="form-label">
              Audit reason (optional)
              <input
                className="input mt-1.5"
                maxLength={500}
                value={reason}
                placeholder="Initial setup"
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          )}
          {editorError && <p className="text-xs font-semibold text-rose-600">{editorError}</p>}
        </form>
      </Modal>
    </>
  )
}
