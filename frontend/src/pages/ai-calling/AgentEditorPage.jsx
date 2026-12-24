import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Plus, Save, Trash2 } from 'lucide-react'
import { Badge, LoadingBlock, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import {
  AGENT_VOICES,
  emptyAgentConfig,
  formatDateTime,
  normalizeAgentConfig,
  splitList,
} from '../../lib/aiCalling'
import { CallingPageHeader, Notice, RequestError } from './shared'

function numberOr(value, fallback = 0) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function optionalNumber(value) {
  if (value === '' || value === null || value === undefined) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function sanitizeConfig(config) {
  const base = normalizeAgentConfig(config)
  return {
    ...base,
    primary_language: base.primary_language.trim() || 'en',
    languages: base.languages.map((item) => String(item).trim()).filter(Boolean),
    voice: base.voice || 'default',
    questions: base.questions
      .filter((item) => String(item.key || '').trim() && String(item.prompt || '').trim())
      .map((item) => ({
        key: String(item.key).trim(),
        prompt: String(item.prompt).trim(),
        field_type: item.field_type || 'text',
        required: Boolean(item.required),
        choices: Array.isArray(item.choices) ? item.choices.filter(Boolean) : [],
        validation: String(item.validation || ''),
      })),
    required_data_fields: base.required_data_fields.map((item) => String(item).trim()).filter(Boolean),
    knowledge_base: base.knowledge_base
      .filter((item) => String(item.title || '').trim() && String(item.content || '').trim())
      .map((item) => ({
        title: String(item.title).trim(),
        content: String(item.content).trim(),
        source: String(item.source || ''),
      })),
    objection_handling: base.objection_handling
      .filter((item) => String(item.objection || '').trim() && String(item.response || '').trim())
      .map((item) => ({
        objection: String(item.objection).trim(),
        response: String(item.response).trim(),
      })),
    human_handoff: {
      enabled: Boolean(base.human_handoff.enabled),
      triggers: base.human_handoff.triggers.map((item) => String(item).trim()).filter(Boolean),
      destination_phone: base.human_handoff.destination_phone || null,
      message: String(base.human_handoff.message || ''),
    },
    max_call_duration_seconds: numberOr(base.max_call_duration_seconds, 180),
    silence_timeout_seconds: numberOr(base.silence_timeout_seconds, 8),
    interruption_enabled: Boolean(base.interruption_enabled),
    recording: {
      enabled: Boolean(base.recording.enabled),
      consent_message: String(base.recording.consent_message || ''),
      retention_days: optionalNumber(base.recording.retention_days),
    },
    compliance: {
      consent_required: Boolean(base.compliance.consent_required),
      allowed_countries: base.compliance.allowed_countries.map((item) => String(item).trim().toUpperCase()).filter(Boolean),
      calling_hours_start: base.compliance.calling_hours_start || '09:00',
      calling_hours_end: base.compliance.calling_hours_end || '20:00',
      timezone: base.compliance.timezone || 'Asia/Kolkata',
      suppress_optouts: Boolean(base.compliance.suppress_optouts),
      recording_notice: String(base.compliance.recording_notice || ''),
    },
    test_call: {
      enabled: Boolean(base.test_call.enabled),
      destination_phone: base.test_call.destination_phone || null,
      dry_run_default: Boolean(base.test_call.dry_run_default),
      max_duration_seconds: numberOr(base.test_call.max_duration_seconds, 60),
    },
  }
}

function QuestionEditor({ questions, onChange }) {
  const update = (index, patch) => onChange(questions.map((item, position) => position === index ? { ...item, ...patch } : item))
  const add = () => onChange([
    ...questions,
    { key: `question_${questions.length + 1}`, prompt: '', field_type: 'text', required: false, choices: [], validation: '' },
  ])
  return (
    <div className="space-y-3 sm:col-span-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-bold uppercase tracking-wider text-muted">Qualification questions</p>
        <button type="button" className="btn-secondary" onClick={add}><Plus size={14} /> Add question</button>
      </div>
      {!questions.length && <p className="text-xs text-muted">No qualification questions yet.</p>}
      {questions.map((question, index) => (
        <div key={`${question.key}-${index}`} className="grid gap-2 rounded-xl bg-surface-2 p-3 sm:grid-cols-2">
          <label className="text-xs font-semibold text-ink-soft">
            Key
            <input className="input mt-1" required value={question.key || ''} onChange={(event) => update(index, { key: event.target.value })} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Field type
            <select className="input mt-1" value={question.field_type || 'text'} onChange={(event) => update(index, { field_type: event.target.value })}>
              {['text', 'number', 'boolean', 'choice', 'date'].map((type) => <option key={type} value={type}>{type}</option>)}
            </select>
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Prompt
            <textarea className="input mt-1 min-h-14" required value={question.prompt || ''} onChange={(event) => update(index, { prompt: event.target.value })} />
          </label>
          {question.field_type === 'choice' && (
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Choices (comma separated)
              <input className="input mt-1" value={(question.choices || []).join(', ')} onChange={(event) => update(index, { choices: splitList(event.target.value) })} />
            </label>
          )}
          <label className="text-xs font-semibold text-ink-soft">
            Validation hint
            <input className="input mt-1" value={question.validation || ''} onChange={(event) => update(index, { validation: event.target.value })} />
          </label>
          <div className="flex items-end justify-between gap-2">
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={Boolean(question.required)} onChange={(event) => update(index, { required: event.target.checked })} />
              Required data
            </label>
            <button type="button" className="btn-secondary text-rose-600" onClick={() => onChange(questions.filter((_, position) => position !== index))}>
              <Trash2 size={14} /> Remove
            </button>
          </div>
        </div>
      ))}
    </div>
  )
}

export default function AgentEditorPage() {
  const { agentId } = useParams()
  const navigate = useNavigate()
  const [agent, setAgent] = useState(null)
  const [versions, setVersions] = useState([])
  const [tab, setTab] = useState('configuration')
  const [form, setForm] = useState({ name: '', description: '', config: emptyAgentConfig() })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [busyKey, setBusyKey] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [testForm, setTestForm] = useState({ destination_phone: '', version_number: '', dry_run: true })
  const [testResult, setTestResult] = useState(null)
  const [rollbackReason, setRollbackReason] = useState('')

  const load = useCallback(async (preserveForm = false) => {
    try {
      const [agentResponse, versionsResponse] = await Promise.all([
        api.get(`/ai-calling/agents/${agentId}`),
        api.get(`/ai-calling/agents/${agentId}/versions`),
      ])
      const loadedAgent = agentResponse.data
      setAgent(loadedAgent)
      setVersions(versionsResponse.data)
      if (!preserveForm) {
        const source = loadedAgent.draft_version?.config || loadedAgent.published_version?.config || emptyAgentConfig()
        setForm({
          name: loadedAgent.name || '',
          description: loadedAgent.description || '',
          config: normalizeAgentConfig(source),
        })
        setTestForm((current) => ({
          ...current,
          version_number: current.version_number || String(loadedAgent.published_version_number || loadedAgent.latest_version_number),
        }))
      }
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }, [agentId])

  useEffect(() => {
    void load()
  }, [load])

  const config = form.config
  const updateConfig = (patch) => setForm((current) => ({ ...current, config: { ...current.config, ...patch } }))
  const updateNested = (section, patch) => setForm((current) => ({
    ...current,
    config: { ...current.config, [section]: { ...current.config[section], ...patch } },
  }))
  const addKnowledge = () => updateConfig({ knowledge_base: [...config.knowledge_base, { title: '', content: '', source: '' }] })
  const updateKnowledge = (index, patch) => updateConfig({
    knowledge_base: config.knowledge_base.map((item, position) => position === index ? { ...item, ...patch } : item),
  })
  const addObjection = () => updateConfig({ objection_handling: [...config.objection_handling, { objection: '', response: '' }] })
  const updateObjection = (index, patch) => updateConfig({
    objection_handling: config.objection_handling.map((item, position) => position === index ? { ...item, ...patch } : item),
  })

  const saveAgent = async (event) => {
    event.preventDefault()
    setSaving(true)
    setError('')
    setNotice('')
    try {
      await api.patch(`/ai-calling/agents/${agentId}`, {
        name: form.name,
        description: form.description || null,
        config: sanitizeConfig(form.config),
      })
      setNotice('Agent draft saved.')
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
      await api.post(`/ai-calling/agents/${agentId}/publish`, { version_number: versionNumber })
      setNotice(`Published version ${versionNumber}.`)
      await load(true)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const createVersion = async (version) => {
    setBusyKey(`clone-${version.version_number}`)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/agents/${agentId}/versions`, {
        config: sanitizeConfig(version.config || {}),
        notes: `Created from version ${version.version_number}`,
      })
      setNotice(`Created a new draft from version ${version.version_number}.`)
      await load()
      setTab('configuration')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const rollbackVersion = async (versionNumber) => {
    const reason = rollbackReason.trim() || window.prompt('Reason for rollback (required):')?.trim() || ''
    if (reason.length < 3) return
    setBusyKey(`rollback-${versionNumber}`)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/agents/${agentId}/rollback`, { version_number: versionNumber, reason })
      setRollbackReason('')
      setNotice(`Rolled back active version to version ${versionNumber}.`)
      await load()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const archiveAgent = async () => {
    if (!window.confirm(`Archive "${agent.name}"? It will no longer be available for new calls.`)) return
    setBusyKey('archive')
    try {
      await api.delete(`/ai-calling/agents/${agentId}`)
      navigate('/ai-calling/agents')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
      setBusyKey('')
    }
  }

  const runTestCall = async (event) => {
    event.preventDefault()
    setBusyKey('test')
    setError('')
    setNotice('')
    setTestResult(null)
    try {
      const payload = {
        destination_phone: testForm.destination_phone,
        dry_run: true,
      }
      if (testForm.version_number) payload.version_number = Number(testForm.version_number)
      const response = await api.post(`/ai-calling/agents/${agentId}/test-call`, payload)
      setTestResult(response.data)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const publishedVersion = useMemo(() => versions.find((item) => item.status === 'published'), [versions])

  if (loading) return <LoadingBlock label="Loading agent editor…" />

  return (
    <div>
      <CallingPageHeader
        title={agent?.name || 'Agent editor'}
        description="Edit the draft configuration, inspect immutable versions, publish, roll back, and validate test-call readiness."
        actions={(
          <>
            <button type="button" className="btn-secondary" onClick={() => navigate('/ai-calling/agents')}><ArrowLeft size={15} /> Back to agents</button>
            <button type="button" className="btn-secondary text-rose-600" disabled={busyKey === 'archive'} onClick={() => void archiveAgent()}><Trash2 size={15} /> Archive</button>
          </>
        )}
      />
      {config && (
        <div className="mb-5 flex flex-wrap items-center gap-2">
          <Badge tone={agent?.status === 'active' ? 'positive' : 'warning'}>{agent?.status}</Badge>
          <Badge tone="warning">Latest v{agent?.latest_version_number}</Badge>
          {agent?.draft_version_number && <Badge tone="warning">Draft v{agent.draft_version_number}</Badge>}
          {agent?.published_version_number && <Badge tone="positive">Published v{agent.published_version_number}</Badge>}
          <span className="text-xs text-muted">Updated {formatDateTime(agent?.updated_at)}</span>
        </div>
      )}
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 flex flex-wrap gap-1 rounded-xl border border-line bg-surface-2 p-1">
        {[['configuration', 'Configuration'], ['versions', `Versions (${versions.length})`], ['test', 'Test call']].map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`rounded-lg px-3 py-2 text-xs font-semibold ${tab === key ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-ink'}`}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'configuration' && (
        <form onSubmit={saveAgent} className="space-y-5">
          <SectionCard title="Identity and voice" description="Who the agent is, how it discloses AI use, and how it speaks." bodyClassName="grid gap-3 p-5 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft">
              Agent name
              <input className="input mt-1" required maxLength={160} value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Voice
              <select className="input mt-1" value={config.voice} onChange={(event) => updateConfig({ voice: event.target.value })}>
                {AGENT_VOICES.map((voice) => <option key={voice} value={voice}>{voice === 'default' ? 'Model default' : voice}</option>)}
              </select>
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Description
              <textarea className="input mt-1 min-h-16" maxLength={4000} value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Business name
              <input className="input mt-1" value={config.business_name} onChange={(event) => updateConfig({ business_name: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Personality
              <input className="input mt-1" value={config.personality} onChange={(event) => updateConfig({ personality: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Identity disclosure
              <textarea className="input mt-1 min-h-16" value={config.identity_disclosure} onChange={(event) => updateConfig({ identity_disclosure: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Primary language
              <input className="input mt-1" value={config.primary_language} onChange={(event) => updateConfig({ primary_language: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Additional languages (comma separated)
              <input className="input mt-1" value={config.languages.join(', ')} onChange={(event) => updateConfig({ languages: splitList(event.target.value) })} />
            </label>
          </SectionCard>

          <SectionCard title="Objective and instructions" description="System prompt, call objective, and qualification questions." bodyClassName="grid gap-3 p-5 sm:grid-cols-2">
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Calling objective
              <textarea className="input mt-1 min-h-16" value={config.calling_objective} onChange={(event) => updateConfig({ calling_objective: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              System instructions
              <textarea className="input mt-1 min-h-28" value={config.system_instructions} onChange={(event) => updateConfig({ system_instructions: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Required data fields (comma separated)
              <input className="input mt-1" value={config.required_data_fields.join(', ')} onChange={(event) => updateConfig({ required_data_fields: splitList(event.target.value) })} />
            </label>
            <QuestionEditor questions={config.questions} onChange={(questions) => updateConfig({ questions })} />
            <label className="text-xs font-semibold text-ink-soft">
              Max call duration (seconds)
              <input className="input mt-1" type="number" min="30" max="3600" value={config.max_call_duration_seconds} onChange={(event) => updateConfig({ max_call_duration_seconds: numberOr(event.target.value, 180) })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Silence timeout (seconds)
              <input className="input mt-1" type="number" min="1" max="120" value={config.silence_timeout_seconds} onChange={(event) => updateConfig({ silence_timeout_seconds: numberOr(event.target.value, 8) })} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft sm:col-span-2">
              <input type="checkbox" checked={config.interruption_enabled} onChange={(event) => updateConfig({ interruption_enabled: event.target.checked })} />
              Allow caller interruptions and barge-in
            </label>
          </SectionCard>

          <SectionCard title="Knowledge and objection handling" description="Facts the agent may use and approved responses to common objections." bodyClassName="space-y-4 p-5">
            <div>
              <div className="mb-2 flex items-center justify-between">
                <p className="text-xs font-bold uppercase tracking-wider text-muted">Knowledge base</p>
                <button type="button" className="btn-secondary" onClick={addKnowledge}><Plus size={14} /> Add item</button>
              </div>
              {!config.knowledge_base.length && <p className="text-xs text-muted">No knowledge entries yet.</p>}
              <div className="space-y-2">
                {config.knowledge_base.map((item, index) => (
                  <div key={index} className="grid gap-2 rounded-xl bg-surface-2 p-3 sm:grid-cols-2">
                    <input className="input" placeholder="Title" value={item.title} onChange={(event) => updateKnowledge(index, { title: event.target.value })} />
                    <input className="input" placeholder="Source reference (optional)" value={item.source || ''} onChange={(event) => updateKnowledge(index, { source: event.target.value })} />
                    <textarea className="input sm:col-span-2" placeholder="Approved knowledge content" value={item.content} onChange={(event) => updateKnowledge(index, { content: event.target.value })} />
                    <button type="button" className="btn-secondary justify-self-start text-rose-600" onClick={() => updateConfig({ knowledge_base: config.knowledge_base.filter((_, position) => position !== index) })}>Remove</button>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <div className="mb-2 flex items-center justify-between">
                <p className="text-xs font-bold uppercase tracking-wider text-muted">Objection handling</p>
                <button type="button" className="btn-secondary" onClick={addObjection}><Plus size={14} /> Add objection</button>
              </div>
              {!config.objection_handling.length && <p className="text-xs text-muted">No objection rules yet.</p>}
              <div className="space-y-2">
                {config.objection_handling.map((item, index) => (
                  <div key={index} className="grid gap-2 rounded-xl bg-surface-2 p-3 sm:grid-cols-2">
                    <input className="input" placeholder="Customer objection" value={item.objection} onChange={(event) => updateObjection(index, { objection: event.target.value })} />
                    <textarea className="input min-h-14" placeholder="Approved response" value={item.response} onChange={(event) => updateObjection(index, { response: event.target.value })} />
                    <button type="button" className="btn-secondary justify-self-start text-rose-600 sm:col-span-2" onClick={() => updateConfig({ objection_handling: config.objection_handling.filter((_, position) => position !== index) })}>Remove</button>
                  </div>
                ))}
              </div>
            </div>
          </SectionCard>

          <SectionCard title="Human handoff, recording, and compliance" description="Disclosure, consent, calling hours, recording, and transfer behavior." bodyClassName="grid gap-3 p-5 sm:grid-cols-2">
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={config.human_handoff.enabled} onChange={(event) => updateNested('human_handoff', { enabled: event.target.checked })} />
              Enable human handoff
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Handoff destination phone
              <input className="input mt-1" value={config.human_handoff.destination_phone || ''} onChange={(event) => updateNested('human_handoff', { destination_phone: event.target.value || null })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Handoff triggers (comma separated)
              <input className="input mt-1" value={config.human_handoff.triggers.join(', ')} onChange={(event) => updateNested('human_handoff', { triggers: splitList(event.target.value) })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Handoff message
              <textarea className="input mt-1 min-h-14" value={config.human_handoff.message} onChange={(event) => updateNested('human_handoff', { message: event.target.value })} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={config.recording.enabled} onChange={(event) => updateNested('recording', { enabled: event.target.checked })} />
              Enable call recording
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Recording retention days
              <input className="input mt-1" type="number" min="1" max="3650" value={config.recording.retention_days ?? ''} onChange={(event) => updateNested('recording', { retention_days: optionalNumber(event.target.value) })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Recording consent message
              <textarea className="input mt-1 min-h-14" value={config.recording.consent_message} onChange={(event) => updateNested('recording', { consent_message: event.target.value })} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={config.compliance.consent_required} onChange={(event) => updateNested('compliance', { consent_required: event.target.checked })} />
              Require recorded automated-call consent
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={config.compliance.suppress_optouts} onChange={(event) => updateNested('compliance', { suppress_optouts: event.target.checked })} />
              Enforce suppression and opt-outs
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Calling hours start
              <input className="input mt-1" type="time" value={config.compliance.calling_hours_start} onChange={(event) => updateNested('compliance', { calling_hours_start: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Calling hours end
              <input className="input mt-1" type="time" value={config.compliance.calling_hours_end} onChange={(event) => updateNested('compliance', { calling_hours_end: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Compliance timezone
              <input className="input mt-1" value={config.compliance.timezone} onChange={(event) => updateNested('compliance', { timezone: event.target.value })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Allowed country codes (comma separated)
              <input className="input mt-1" placeholder="IN, AE" value={config.compliance.allowed_countries.join(', ')} onChange={(event) => updateNested('compliance', { allowed_countries: splitList(event.target.value).map((item) => item.toUpperCase()) })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
              Recording notice
              <textarea className="input mt-1 min-h-14" value={config.compliance.recording_notice} onChange={(event) => updateNested('compliance', { recording_notice: event.target.value })} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-soft">
              <input type="checkbox" checked={config.test_call.enabled} onChange={(event) => updateNested('test_call', { enabled: event.target.checked })} />
              Allow test-call readiness checks
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Default test-call destination
              <input className="input mt-1" value={config.test_call.destination_phone || ''} onChange={(event) => updateNested('test_call', { destination_phone: event.target.value || null })} />
            </label>
            <label className="text-xs font-semibold text-ink-soft">
              Test-call max duration (seconds)
              <input className="input mt-1" type="number" min="10" max="600" value={config.test_call.max_duration_seconds} onChange={(event) => updateNested('test_call', { max_duration_seconds: numberOr(event.target.value, 60) })} />
            </label>
          </SectionCard>

          <div className="sticky bottom-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface/95 p-4 shadow-lg backdrop-blur">
            <p className="text-xs text-muted">Saving edits updates the current draft or creates a new draft version. Published versions stay immutable.</p>
            <div className="flex gap-2">
              {agent?.draft_version_number && (
                <button type="button" className="btn-secondary" disabled={saving || busyKey === `publish-${agent.draft_version_number}`} onClick={() => void publishVersion(agent.draft_version_number)}>
                  Publish v{agent.draft_version_number}
                </button>
              )}
              <button type="submit" className="btn-primary" disabled={saving}><Save size={15} /> {saving ? 'Saving…' : 'Save draft'}</button>
            </div>
          </div>
        </form>
      )}

      {tab === 'versions' && (
        <SectionCard title="Version history" description="Published versions are immutable. Clone any version into a new draft or roll back to a previously published version." bodyClassName="divide-y divide-line">
          {!versions.length && <p className="p-5 text-sm text-muted">No versions found.</p>}
          {versions.map((version) => (
            <div key={version.id} className="flex flex-wrap items-start justify-between gap-4 p-5">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-bold text-ink">Version {version.version_number}</p>
                  <Badge tone={version.status === 'published' ? 'positive' : version.status === 'draft' ? 'warning' : 'neutral'}>{version.status}</Badge>
                  {publishedVersion?.version_number === version.version_number && <Badge tone="positive">active</Badge>}
                </div>
                <p className="text-xs text-muted">Created {formatDateTime(version.created_at)}{version.published_at ? ` · Published ${formatDateTime(version.published_at)}` : ''}</p>
                {version.notes && <p className="text-xs text-ink-soft">{version.notes}</p>}
                <p className="text-xs text-muted">Voice: {version.config?.voice || 'default'} · Max duration: {version.config?.max_call_duration_seconds || '—'}s · Questions: {(version.config?.questions || []).length}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setForm((current) => ({ ...current, config: normalizeAgentConfig(version.config) }))
                    setTab('configuration')
                    setNotice(`Loaded version ${version.version_number} into the editor. Save to create or update a draft.`)
                  }}
                >
                  Load in editor
                </button>
                <button type="button" className="btn-secondary" disabled={Boolean(busyKey)} onClick={() => void createVersion(version)}>
                  {busyKey === `clone-${version.version_number}` ? 'Creating…' : 'Clone as new draft'}
                </button>
                {version.status === 'draft' && (
                  <button type="button" className="btn-primary" disabled={Boolean(busyKey)} onClick={() => void publishVersion(version.version_number)}>
                    {busyKey === `publish-${version.version_number}` ? 'Publishing…' : 'Publish'}
                  </button>
                )}
                {version.status === 'archived' && version.published_at && (
                  <button type="button" className="btn-secondary" disabled={Boolean(busyKey)} onClick={() => void rollbackVersion(version.version_number)}>
                    {busyKey === `rollback-${version.version_number}` ? 'Rolling back…' : 'Roll back to this version'}
                  </button>
                )}
              </div>
            </div>
          ))}
          <div className="p-5">
            <label className="block max-w-md text-xs font-semibold text-ink-soft">
              Rollback reason (optional when using prompt)
              <input className="input mt-1" placeholder="Reason recorded in audit trail" value={rollbackReason} onChange={(event) => setRollbackReason(event.target.value)} />
            </label>
          </div>
        </SectionCard>
      )}

      {tab === 'test' && (
        <div className="grid gap-5 xl:grid-cols-2">
          <SectionCard title="Test-call readiness" description="Validates the selected agent version, phone format, and test-call configuration before dispatch. This is a dry-run readiness check, not a carrier call." bodyClassName="p-5">
            <form className="space-y-3" onSubmit={runTestCall}>
              <label className="block text-xs font-semibold text-ink-soft">
                Destination phone (E.164)
                <input className="input mt-1" required pattern="^\+?[1-9]\d{6,14}$" placeholder="+91..." value={testForm.destination_phone} onChange={(event) => setTestForm((current) => ({ ...current, destination_phone: event.target.value }))} />
              </label>
              <label className="block text-xs font-semibold text-ink-soft">
                Version
                <select className="input mt-1" value={testForm.version_number} onChange={(event) => setTestForm((current) => ({ ...current, version_number: event.target.value }))}>
                  <option value="">Latest draft or published</option>
                  {versions.map((version) => <option key={version.id} value={version.version_number}>v{version.version_number} · {version.status}</option>)}
                </select>
              </label>
              <button type="submit" className="btn-primary" disabled={busyKey === 'test'}>{busyKey === 'test' ? 'Checking…' : 'Validate test call'}</button>
            </form>
          </SectionCard>
          <SectionCard title="Readiness result" description="Configuration summary returned by the backend." bodyClassName="p-5">
            {testResult ? (
              <div className="space-y-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="positive">{testResult.status}</Badge>
                  <span className="text-xs text-muted">Version {testResult.version_number} · {testResult.version_status}</span>
                </div>
                <p className="text-xs text-ink-soft">Destination: {testResult.destination_phone}</p>
                <pre className="max-h-72 overflow-auto rounded-xl bg-surface-2 p-3 text-xs">{JSON.stringify(testResult.configuration_summary, null, 2)}</pre>
              </div>
            ) : <p className="text-sm text-muted">Run a readiness check to see the resolved configuration.</p>}
          </SectionCard>
        </div>
      )}
    </div>
  )
}
