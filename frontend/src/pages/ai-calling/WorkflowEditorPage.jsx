import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Plus, Save, Trash2 } from 'lucide-react'
import { Badge, LoadingBlock, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, Notice, RequestError } from './shared'

const STEP_TYPES = ['message', 'question', 'condition', 'transfer', 'end']
const OPERATORS = ['equals', 'not_equals', 'contains', 'gt', 'lt', 'exists']

function normalizeConfig(config = {}) {
  const steps = Array.isArray(config.steps) ? config.steps.map((step) => ({
    key: step.key || '',
    type: step.type || 'question',
    text: step.text || '',
    next_step: step.next_step || null,
    branches: Array.isArray(step.branches) ? step.branches.map((branch) => ({
      field: branch.field || '',
      operator: branch.operator || 'equals',
      value: branch.value,
      next_step: branch.next_step || '',
    })) : [],
  })) : []
  return {
    start_step: config.start_step || steps[0]?.key || '',
    fallback_step: config.fallback_step || null,
    steps,
  }
}

function parseBranchValue(raw) {
  if (typeof raw !== 'string') return raw
  const trimmed = raw.trim()
  if (!trimmed) return ''
  if (trimmed === 'true') return true
  if (trimmed === 'false') return false
  if (trimmed === 'null') return null
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) return Number(trimmed)
  if ((trimmed.startsWith('[') && trimmed.endsWith(']')) || (trimmed.startsWith('{') && trimmed.endsWith('}'))) {
    try {
      return JSON.parse(trimmed)
    } catch {
      return trimmed
    }
  }
  return trimmed
}

function displayBranchValue(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

function cleanStep(step) {
  return {
    key: String(step.key || '').trim(),
    type: step.type || 'question',
    text: String(step.text || ''),
    next_step: step.next_step || null,
    branches: step.branches
      .filter((branch) => branch.field || branch.next_step || String(displayBranchValue(branch.value)).trim())
      .map((branch) => ({
        field: String(branch.field || '').trim(),
        operator: branch.operator || 'equals',
        value: parseBranchValue(branch.value),
        next_step: String(branch.next_step || '').trim(),
      })),
  }
}

function validateWorkflow(config) {
  const steps = config.steps.map(cleanStep)
  if (!steps.length) return { error: 'Add at least one workflow step.' }
  const keys = new Set()
  for (const step of steps) {
    if (!step.key) return { error: 'Every step needs a key.' }
    if (keys.has(step.key)) return { error: `Step key "${step.key}" is duplicated.` }
    keys.add(step.key)
  }
  if (!keys.has(config.start_step)) return { error: 'Select a valid start step.' }
  if (config.fallback_step && !keys.has(config.fallback_step)) return { error: 'Fallback step is missing.' }
  for (const step of steps) {
    if (step.next_step && !keys.has(step.next_step)) return { error: `Step "${step.key}" points to missing next step "${step.next_step}".` }
    for (const branch of step.branches) {
      if (!branch.field || !branch.next_step) return { error: `Complete every branch on step "${step.key}" or remove incomplete rows.` }
      if (!keys.has(branch.next_step)) return { error: `Branch on "${step.key}" points to missing step "${branch.next_step}".` }
    }
  }
  return { error: '' }
}

export default function WorkflowEditorPage() {
  const { workflowId } = useParams()
  const navigate = useNavigate()
  const [workflow, setWorkflow] = useState(null)
  const [versions, setVersions] = useState([])
  const [tab, setTab] = useState('builder')
  const [form, setForm] = useState({ name: '', description: '', config: normalizeConfig({}) })
  const [variablesText, setVariablesText] = useState('{}')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [busyKey, setBusyKey] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const load = useCallback(async (preserveForm = false) => {
    try {
      const [workflowResponse, versionsResponse] = await Promise.all([
        api.get(`/ai-calling/workflows/${workflowId}`),
        api.get(`/ai-calling/workflows/${workflowId}/versions`),
      ])
      const loaded = workflowResponse.data
      setWorkflow(loaded)
      setVersions(versionsResponse.data)
      if (!preserveForm) {
        const source = loaded.draft_version?.config || loaded.published_version?.config || {}
        setForm({
          name: loaded.name || '',
          description: loaded.description || '',
          config: normalizeConfig(source),
        })
        setVariablesText(JSON.stringify(source.variables || {}, null, 2))
      }
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }, [workflowId])

  useEffect(() => {
    void load()
  }, [load])

  const config = form.config
  const keys = useMemo(() => config.steps.map((step) => step.key).filter(Boolean), [config.steps])

  const updateStep = (index, patch) => setForm((current) => ({
    ...current,
    config: {
      ...current.config,
      steps: current.config.steps.map((step, position) => position === index ? { ...step, ...patch } : step),
    },
  }))

  const addStep = () => {
    let number = config.steps.length + 1
    while (config.steps.some((step) => step.key === `step_${number}`)) number += 1
    const key = `step_${number}`
    setForm((current) => ({
      ...current,
      config: {
        ...current.config,
        steps: [...current.config.steps, { key, type: 'question', text: '', next_step: null, branches: [] }],
      },
    }))
  }

  const removeStep = (index) => {
    const removedKey = config.steps[index]?.key
    if (config.steps.length <= 1) return
    const remaining = config.steps.filter((_, position) => position !== index)
    const remainingKeys = new Set(remaining.map((step) => step.key))
    const cleaned = remaining.map((step) => ({
      ...step,
      next_step: step.next_step === removedKey || !remainingKeys.has(step.next_step) ? null : step.next_step,
      branches: step.branches.filter((branch) => remainingKeys.has(branch.next_step) && branch.next_step !== removedKey),
    }))
    setForm((current) => ({
      ...current,
      config: {
        ...current.config,
        start_step: current.config.start_step === removedKey ? cleaned[0]?.key || '' : current.config.start_step,
        fallback_step: remainingKeys.has(current.config.fallback_step) ? current.config.fallback_step : null,
        steps: cleaned,
      },
    }))
  }

  const addBranch = (stepIndex) => updateStep(stepIndex, {
    branches: [...config.steps[stepIndex].branches, { field: '', operator: 'equals', value: '', next_step: '' }],
  })

  const updateBranch = (stepIndex, branchIndex, patch) => updateStep(stepIndex, {
    branches: config.steps[stepIndex].branches.map((branch, position) => position === branchIndex ? { ...branch, ...patch } : branch),
  })

  const removeBranch = (stepIndex, branchIndex) => updateStep(stepIndex, {
    branches: config.steps[stepIndex].branches.filter((_, position) => position !== branchIndex),
  })

  const buildConfig = () => {
    let variables
    try {
      variables = JSON.parse(variablesText.trim() || '{}')
    } catch {
      throw new Error('Workflow variables must be valid JSON.')
    }
    if (!variables || Array.isArray(variables) || typeof variables !== 'object') {
      throw new Error('Workflow variables must be a JSON object.')
    }
    return {
      start_step: config.start_step,
      fallback_step: config.fallback_step || null,
      variables,
      steps: config.steps.map(cleanStep),
    }
  }

  const saveWorkflow = async (event) => {
    event.preventDefault()
    setError('')
    setNotice('')
    let nextConfig
    try {
      nextConfig = buildConfig()
    } catch (buildError) {
      setError(buildError.message)
      return
    }
    const validation = validateWorkflow({ ...config, steps: nextConfig.steps })
    if (validation.error) {
      setError(validation.error)
      return
    }
    setSaving(true)
    try {
      await api.patch(`/ai-calling/workflows/${workflowId}`, {
        name: form.name,
        description: form.description || null,
        config: nextConfig,
      })
      setNotice('Workflow draft saved.')
      await load(true)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const publishVersion = async (versionNumber) => {
    setBusyKey(`publish-${versionNumber}`)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/workflows/${workflowId}/publish`, { version_number: versionNumber })
      setNotice(`Published workflow version ${versionNumber}.`)
      await load(true)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const cloneVersion = async (version) => {
    setBusyKey(`clone-${version.version_number}`)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/workflows/${workflowId}/versions`, {
        config: normalizeConfig(version.config),
        notes: `Created from version ${version.version_number}`,
      })
      setNotice(`Created a new draft from version ${version.version_number}.`)
      await load()
      setTab('builder')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const archiveWorkflow = async () => {
    if (!window.confirm(`Archive workflow "${workflow?.name}"?`)) return
    setBusyKey('archive')
    try {
      await api.delete(`/ai-calling/workflows/${workflowId}`)
      navigate('/ai-calling/workflows')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
      setBusyKey('')
    }
  }

  if (loading) return <LoadingBlock label="Loading workflow builder…" />

  return (
    <div>
      <CallingPageHeader
        title={workflow?.name || 'Workflow builder'}
        description="Design conversation steps and conditional branches, then publish immutable versions for campaigns."
        actions={(
          <>
            <button type="button" className="btn-secondary" onClick={() => navigate('/ai-calling/workflows')}><ArrowLeft size={15} /> Back to workflows</button>
            <button type="button" className="btn-secondary text-rose-600" disabled={busyKey === 'archive'} onClick={() => void archiveWorkflow()}><Trash2 size={15} /> Archive</button>
          </>
        )}
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Badge tone={workflow?.status === 'published' ? 'positive' : 'warning'}>{workflow?.status}</Badge>
        <Badge tone="warning">Latest v{workflow?.latest_version_number}</Badge>
        {workflow?.draft_version_number && <Badge tone="warning">Draft v{workflow.draft_version_number}</Badge>}
        {workflow?.published_version_number && <Badge tone="positive">Published v{workflow.published_version_number}</Badge>}
        <span className="text-xs text-muted">Updated {formatDateTime(workflow?.updated_at)}</span>
      </div>
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 flex flex-wrap gap-1 rounded-xl border border-line bg-surface-2 p-1">
        {[['builder', 'Builder'], ['versions', `Versions (${versions.length})`]].map(([key, label]) => (
          <button key={key} type="button" className={`rounded-lg px-3 py-2 text-xs font-semibold ${tab === key ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-ink'}`} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>

      {tab === 'builder' && (
        <form onSubmit={saveWorkflow} className="space-y-5">
          <SectionCard title="Workflow details" bodyClassName="grid gap-3 p-5 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">
              Name
              <input className="input mt-1" required value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Description
              <input className="input mt-1" value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Start step
              <select className="input mt-1" value={config.start_step} onChange={(event) => setForm((current) => ({ ...current, config: { ...current.config, start_step: event.target.value } }))}>
                <option value="">Select start step</option>
                {keys.map((key) => <option key={key} value={key}>{key}</option>)}
              </select>
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Fallback step
              <select className="input mt-1" value={config.fallback_step || ''} onChange={(event) => setForm((current) => ({ ...current, config: { ...current.config, fallback_step: event.target.value || null } }))}>
                <option value="">None</option>
                {keys.map((key) => <option key={key} value={key}>{key}</option>)}
              </select>
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Variables (JSON object, available to runtime expressions)
              <textarea className="input mt-1 min-h-20 font-mono text-xs" value={variablesText} onChange={(event) => setVariablesText(event.target.value)} />
            </label>
          </SectionCard>

          <SectionCard
            title="Conversation steps"
            description="Steps execute from start_step through next_step. Branches can override the default next step based on collected fields."
            action={<button type="button" className="btn-secondary" onClick={addStep}><Plus size={14} /> Add step</button>}
            bodyClassName="space-y-4 p-5"
          >
            {config.steps.map((step, index) => (
              <div key={`${step.key}-${index}`} className="rounded-2xl border border-line bg-surface-2 p-4">
                <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
                  <div className="grid flex-1 gap-3 sm:grid-cols-2">
                    <label className="text-xs font-semibold text-ink-soft">
                      Step key
                      <input className="input mt-1 font-mono" value={step.key} disabled title="Step keys are stable identifiers used by references." />
                    </label>
                    <label className="text-xs font-semibold text-ink-soft">
                      Type
                      <select className="input mt-1" value={step.type} onChange={(event) => updateStep(index, { type: event.target.value, next_step: event.target.value === 'end' ? null : step.next_step })}>
                        {STEP_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
                      </select>
                    </label>
                  </div>
                  <button type="button" className="btn-secondary text-rose-600" disabled={config.steps.length <= 1} onClick={() => removeStep(index)}><Trash2 size={14} /> Remove step</button>
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
                    {step.type === 'condition' ? 'Condition expression / text' : 'Message or question text'}
                    <textarea className="input mt-1 min-h-16" value={step.text} onChange={(event) => updateStep(index, { text: event.target.value })} />
                  </label>
                  <label className="text-xs font-semibold text-ink-soft">
                    Default next step
                    <select className="input mt-1" value={step.next_step || ''} disabled={step.type === 'end'} onChange={(event) => updateStep(index, { next_step: event.target.value || null })}>
                      <option value="">None</option>
                      {keys.filter((key) => key !== step.key).map((key) => <option key={key} value={key}>{key}</option>)}
                    </select>
                  </label>
                </div>

                <div className="mt-4 border-t border-line pt-3">
                  <div className="mb-2 flex items-center justify-between">
                    <p className="text-[11px] font-bold uppercase tracking-wider text-muted">Conditional branches</p>
                    <button type="button" className="btn-secondary" onClick={() => addBranch(index)}><Plus size={13} /> Add branch</button>
                  </div>
                  {!step.branches.length && <p className="text-xs text-muted">No branches. The default next step is used.</p>}
                  <div className="space-y-2">
                    {step.branches.map((branch, branchIndex) => (
                      <div key={branchIndex} className="grid gap-2 rounded-xl bg-surface p-3 sm:grid-cols-7">
                        <input className="input sm:col-span-2" placeholder="Field" value={branch.field} onChange={(event) => updateBranch(index, branchIndex, { field: event.target.value })} />
                        <select className="input" value={branch.operator} onChange={(event) => updateBranch(index, branchIndex, { operator: event.target.value })}>
                          {OPERATORS.map((operator) => <option key={operator} value={operator}>{operator}</option>)}
                        </select>
                        <input className="input sm:col-span-2" placeholder="Value (text, number, JSON)" value={displayBranchValue(branch.value)} onChange={(event) => updateBranch(index, branchIndex, { value: event.target.value })} />
                        <select className="input" value={branch.next_step} onChange={(event) => updateBranch(index, branchIndex, { next_step: event.target.value })}>
                          <option value="">Next step</option>
                          {keys.map((key) => <option key={key} value={key}>{key}</option>)}
                        </select>
                        <button type="button" className="btn-secondary justify-center text-rose-600" onClick={() => removeBranch(index, branchIndex)}><Trash2 size={14} /></button>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ))}
          </SectionCard>

          <div className="sticky bottom-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface/95 p-4 shadow-lg backdrop-blur">
            <p className="text-xs text-muted">Saving updates the current draft or creates a new draft version. Published versions cannot be edited.</p>
            <div className="flex gap-2">
              {workflow?.draft_version_number && (
                <button type="button" className="btn-secondary" disabled={saving || busyKey === `publish-${workflow.draft_version_number}`} onClick={() => void publishVersion(workflow.draft_version_number)}>
                  Publish v{workflow.draft_version_number}
                </button>
              )}
              <button type="submit" className="btn-primary" disabled={saving}><Save size={15} /> {saving ? 'Saving…' : 'Save draft'}</button>
            </div>
          </div>
        </form>
      )}

      {tab === 'versions' && (
        <SectionCard title="Workflow versions" description="Published versions are immutable. Clone any version into a new draft or publish the current draft." bodyClassName="divide-y divide-line">
          {!versions.length && <p className="p-5 text-sm text-muted">No versions found.</p>}
          {versions.map((version) => (
            <div key={version.id} className="flex flex-wrap items-start justify-between gap-4 p-5">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-bold text-ink">Version {version.version_number}</p>
                  <Badge tone={version.status === 'published' ? 'positive' : version.status === 'draft' ? 'warning' : 'neutral'}>{version.status}</Badge>
                  {workflow?.published_version_number === version.version_number && <Badge tone="positive">active</Badge>}
                </div>
                <p className="text-xs text-muted">Created {formatDateTime(version.created_at)}{version.published_at ? ` · Published ${formatDateTime(version.published_at)}` : ''}</p>
                {version.notes && <p className="text-xs text-ink-soft">{version.notes}</p>}
                <p className="text-xs text-muted">{version.config?.steps?.length || 0} steps · start {version.config?.start_step || '—'}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setForm((current) => ({ ...current, config: normalizeConfig(version.config) }))
                    setVariablesText(JSON.stringify(version.config?.variables || {}, null, 2))
                    setTab('builder')
                    setNotice(`Loaded version ${version.version_number} into the builder. Save to create or update a draft.`)
                  }}
                >
                  Load in builder
                </button>
                <button type="button" className="btn-secondary" disabled={Boolean(busyKey)} onClick={() => void cloneVersion(version)}>
                  {busyKey === `clone-${version.version_number}` ? 'Creating…' : 'Clone as new draft'}
                </button>
                {version.status === 'draft' && (
                  <button type="button" className="btn-primary" disabled={Boolean(busyKey)} onClick={() => void publishVersion(version.version_number)}>
                    {busyKey === `publish-${version.version_number}` ? 'Publishing…' : 'Publish'}
                  </button>
                )}
              </div>
            </div>
          ))}
        </SectionCard>
      )}
    </div>
  )
}
