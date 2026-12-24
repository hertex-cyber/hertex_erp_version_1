import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Plus, Search, Trash2, Workflow } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { WORKFLOW_TEMPLATES, buildWorkflowTemplate, formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, InlineEmpty, Notice, RequestError } from './shared'

export default function WorkflowsPage() {
  const navigate = useNavigate()
  const [workflows, setWorkflows] = useState([])
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ name: '', description: '', template_id: WORKFLOW_TEMPLATES[0].id, business_name: '' })

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const response = await api.get('/ai-calling/workflows')
      setWorkflows(response.data)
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
    const needle = query.trim().toLowerCase()
    if (!needle) return workflows
    return workflows.filter((item) => [item.name, item.description, item.status].some((value) => String(value || '').toLowerCase().includes(needle)))
  }, [query, workflows])

  const createWorkflow = async (event) => {
    event.preventDefault()
    setCreating(true)
    setError('')
    const template = buildWorkflowTemplate(form.template_id, form.business_name)
    try {
      const response = await api.post('/ai-calling/workflows', {
        name: form.name || template.name,
        description: form.description || template.description,
        config: template.config,
      })
      setModalOpen(false)
      navigate(`/ai-calling/workflows/${response.data.id}`)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setCreating(false)
    }
  }

  const publishWorkflow = async (workflow) => {
    setBusyId(workflow.id)
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/workflows/${workflow.id}/publish`, {})
      setNotice(`Published ${workflow.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  const archiveWorkflow = async (workflow) => {
    if (!window.confirm(`Archive workflow "${workflow.name}"?`)) return
    setBusyId(workflow.id)
    setError('')
    setNotice('')
    try {
      await api.delete(`/ai-calling/workflows/${workflow.id}`)
      setNotice(`Archived ${workflow.name}.`)
      await refresh()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="AI calling workflows"
        description="Create reusable conversation flows from templates, edit steps and branches, and publish immutable versions."
        onRefresh={refresh}
        refreshing={refreshing}
        actions={<button type="button" className="btn-primary" onClick={() => { setError(''); setModalOpen(true) }}><Plus size={15} /> New workflow</button>}
      />
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>
      <SectionCard
        title="Workflow library"
        description={`${workflows.length} active workflow${workflows.length === 1 ? '' : 's'}.`}
        action={(
          <div className="relative w-full max-w-64">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <input className="input pl-9" placeholder="Search workflows…" value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
        )}
        bodyClassName="divide-y divide-line"
      >
        {loading && <p className="p-5 text-sm text-muted">Loading workflows…</p>}
        {!loading && !filtered.length && (
          <InlineEmpty icon={Workflow} title={workflows.length ? 'No matching workflows' : 'No workflows yet'} description={workflows.length ? 'Adjust your search.' : 'Start from one of ten conversation templates, then customize steps and branches.'} />
        )}
        {filtered.map((workflow) => (
          <div key={workflow.id} className="flex flex-wrap items-center justify-between gap-4 p-5">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Link to={`/ai-calling/workflows/${workflow.id}`} className="text-sm font-bold text-ink hover:text-primary">{workflow.name}</Link>
                <Badge tone={workflow.status === 'published' ? 'positive' : 'warning'}>{workflow.status}</Badge>
                {workflow.published_version_number && <Badge tone="positive">published v{workflow.published_version_number}</Badge>}
                {workflow.draft_version_number && <Badge tone="warning">draft v{workflow.draft_version_number}</Badge>}
              </div>
              {workflow.description && <p className="mt-1 max-w-2xl text-xs text-muted">{workflow.description}</p>}
              <p className="mt-1 text-[11px] text-muted">{workflow.draft_version?.config?.steps?.length ?? workflow.published_version?.config?.steps?.length ?? 0} steps · Updated {formatDateTime(workflow.updated_at)}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link to={`/ai-calling/workflows/${workflow.id}`} className="btn-secondary">Open builder</Link>
              {workflow.draft_version_number && (
                <button type="button" className="btn-secondary" disabled={busyId === workflow.id} onClick={() => void publishWorkflow(workflow)}>
                  {busyId === workflow.id ? 'Publishing…' : `Publish v${workflow.draft_version_number}`}
                </button>
              )}
              <button type="button" className="btn-secondary text-rose-600" disabled={busyId === workflow.id} onClick={() => void archiveWorkflow(workflow)}><Trash2 size={14} /> Archive</button>
            </div>
          </div>
        ))}
      </SectionCard>

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Create workflow"
        description="Choose a template as a starting point. Every step and branch can be edited in the builder."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setModalOpen(false)}>Cancel</button>
            <button type="submit" form="new-workflow-form" className="btn-primary" disabled={creating}>{creating ? 'Creating…' : 'Create workflow'}</button>
          </>
        )}
      >
        <form id="new-workflow-form" className="grid gap-3 sm:grid-cols-2" onSubmit={createWorkflow}>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Template
            <select className="input mt-1" value={form.template_id} onChange={(event) => setForm((current) => ({ ...current, template_id: event.target.value }))}>
              {WORKFLOW_TEMPLATES.map((template) => <option key={template.id} value={template.id}>{template.label}</option>)}
            </select>
            <span className="mt-1 block text-[11px] font-normal text-muted">{WORKFLOW_TEMPLATES.find((item) => item.id === form.template_id)?.description}</span>
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Workflow name (optional)
            <input className="input mt-1" placeholder={WORKFLOW_TEMPLATES.find((item) => item.id === form.template_id)?.label} value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft">
            Business name for script
            <input className="input mt-1" placeholder="Use {business_name} placeholder" value={form.business_name} onChange={(event) => setForm((current) => ({ ...current, business_name: event.target.value }))} />
          </label>
          <label className="text-xs font-semibold text-ink-soft sm:col-span-2">
            Description
            <textarea className="input mt-1 min-h-16" value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
          </label>
        </form>
      </Modal>
    </div>
  )
}
