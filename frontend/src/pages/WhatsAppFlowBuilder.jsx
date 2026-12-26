import { useEffect, useMemo, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  Clock3,
  Copy,
  Eye,
  GitBranch,
  Hand,
  LayoutGrid,
  MessageSquare,
  Package,
  Play,
  Plus,
  Save,
  Send,
  Trash2,
  Workflow,
} from 'lucide-react'
import { RemoteSelect } from '../components/Form'
import { Badge, EmptyState, LoadingBlock, Modal, PageHeader, SectionCard, Spinner } from '../components/ui'
import { api, apiErrorMessage } from '../lib/api'
import { useAuth } from '../store/auth'
import { toast } from '../store/toast'

const BLOCK_TYPES = [
  { type: 'text', label: 'Text message', icon: MessageSquare, hint: 'Simple outbound message' },
  { type: 'buttons', label: 'Buttons', icon: LayoutGrid, hint: 'Quick-reply buttons with branching' },
  { type: 'carousel', label: 'Carousel', icon: Copy, hint: 'Swipeable product cards' },
  { type: 'catalogue', label: 'Catalogue', icon: Package, hint: 'Product / catalogue picker' },
  { type: 'wait', label: 'Wait', icon: Clock3, hint: 'Delay before the next block' },
  { type: 'branch', label: 'Condition', icon: GitBranch, hint: 'Branch on lead or reply data' },
  { type: 'handoff', label: 'Human handoff', icon: Hand, hint: 'Create a follow-up task' },
  { type: 'exit', label: 'Exit', icon: Workflow, hint: 'End the journey' },
]

const SEND_ACTIONS = new Set(['text', 'buttons', 'carousel', 'catalogue'])

function makeStep(type, steps = []) {
  const key = `step_${Date.now().toString(36)}_${steps.length}_${Math.random().toString(36).slice(2, 6)}`
  if (type === 'buttons') {
    return {
      key,
      action: 'send_whatsapp',
      channel: 'whatsapp',
      body: '',
      message: { type: 'buttons', buttons: [{ id: 'option_1', title: 'Option 1' }] },
      wait_for_reply: true,
      reply_routes: {},
    }
  }
  if (type === 'carousel') {
    return {
      key,
      action: 'send_whatsapp',
      channel: 'whatsapp',
      body: '',
      message: {
        type: 'carousel',
        cards: [{ title: 'Card one', body: '', image_url: '', button: { id: 'card_1', title: 'View' } }],
      },
    }
  }
  if (type === 'catalogue') {
    return {
      key,
      action: 'send_whatsapp',
      channel: 'whatsapp',
      body: 'Browse our products',
      message: { type: 'catalogue', catalog_id: '', products: [], button_label: 'View products' },
    }
  }
  if (type === 'wait') return { key, action: 'wait', minutes: 5 }
  if (type === 'branch') {
    return {
      key,
      action: 'branch',
      conditions: { status: 'contacted' },
      on_true: '',
      on_false: '',
    }
  }
  if (type === 'handoff') {
    return { key, action: 'create_activity', activity_type: 'task', subject: 'WhatsApp human handoff' }
  }
  if (type === 'exit') return { key, action: 'exit', reason: 'flow_complete' }
  return { key, action: 'send_whatsapp', channel: 'whatsapp', body: '', message: { type: 'text' } }
}

function blockType(step) {
  if (!step || typeof step !== 'object') return 'text'
  if (step.action === 'wait') return 'wait'
  if (step.action === 'branch') return 'branch'
  if (step.action === 'exit') return 'exit'
  if (step.action === 'create_activity') return 'handoff'
  const type = String(step.message?.type || 'text').toLowerCase()
  return SEND_ACTIONS.has(type) ? type : 'text'
}

function Field({ label, hint, children }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-semibold text-ink">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[11px] leading-relaxed text-muted">{hint}</span>}
    </label>
  )
}

function TargetSelect({ steps, index, value, onChange, label }) {
  return (
    <Field label={label}>
      <select
        className="input"
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">Next block</option>
        {steps
          .map((step, stepIndex) => ({ step, stepIndex }))
          .filter(({ stepIndex }) => stepIndex !== index)
          .map(({ step, stepIndex }) => (
            <option key={`${step?.key || stepIndex}-${stepIndex}`} value={step?.key || String(stepIndex)}>
              {stepIndex + 1}. {step?.key || blockType(step)}
            </option>
          ))}
      </select>
    </Field>
  )
}

function MessagePreview({ step }) {
  const type = blockType(step)
  if (type === 'wait') {
    return (
      <div className="mx-auto flex max-w-sm items-center gap-3 rounded-2xl border border-dashed border-line bg-surface-2 p-4 text-sm text-muted">
        <Clock3 size={18} /> Wait {step?.minutes ?? 0} minute(s) before continuing
      </div>
    )
  }
  if (type === 'branch') {
    return (
      <div className="mx-auto max-w-sm space-y-2 rounded-2xl border border-dashed border-line bg-surface-2 p-4 text-xs text-muted">
        <p className="flex items-center gap-2 font-semibold text-ink"><GitBranch size={16} /> Condition block</p>
        <pre className="overflow-auto rounded-lg bg-forest/5 p-2">{JSON.stringify(step?.conditions || {}, null, 2)}</pre>
        <p>True → {step?.on_true || 'next block'} · False → {step?.on_false || 'next block'}</p>
      </div>
    )
  }
  if (type === 'exit' || type === 'handoff') {
    return (
      <div className="mx-auto max-w-sm rounded-2xl border border-dashed border-line bg-surface-2 p-4 text-sm text-muted">
        {type === 'exit' ? `Exit: ${step?.reason || 'completed'}` : `Task: ${step?.subject || 'Follow up'}`}
      </div>
    )
  }

  const bubbleClass = 'max-w-md rounded-2xl rounded-br-sm bg-[#dcf8c6] px-4 py-3 text-sm text-[#1f2c24] shadow-sm'
  if (type === 'buttons') {
    return (
      <div className="mx-auto max-w-md space-y-2">
        <div className={bubbleClass}>{step?.body || 'Your message'}</div>
        {(step?.message?.buttons || []).map((button, index) => (
          <div key={`${button?.id || index}-${index}`} className="ml-auto w-fit rounded-xl border border-[#128c7e] px-4 py-1.5 text-xs font-semibold text-[#128c7e]">
            {button?.title || `Option ${index + 1}`}
          </div>
        ))}
      </div>
    )
  }
  if (type === 'carousel') {
    return (
      <div className="mx-auto max-w-md space-y-2">
        {(step?.message?.cards || []).map((card, index) => (
          <div key={`${card?.button?.id || index}-${index}`} className={bubbleClass}>
            {card?.image_url && (
              <div className="mb-2 h-24 rounded-lg bg-forest/10 text-center text-[11px] leading-[6rem] text-muted">
                Image preview
              </div>
            )}
            <p className="font-semibold">{card?.title || `Card ${index + 1}`}</p>
            <p className="mt-1 whitespace-pre-wrap">{card?.body || 'Card body'}</p>
            <p className="mt-2 text-xs font-bold text-[#128c7e]">{card?.button?.title || 'View'}</p>
          </div>
        ))}
      </div>
    )
  }
  if (type === 'catalogue') {
    const products = step?.message?.products || []
    return (
      <div className="mx-auto max-w-md space-y-2">
        <div className={bubbleClass}>{step?.body || 'Browse our products'}</div>
        <div className="rounded-2xl border border-line bg-surface p-3">
          <p className="text-xs font-semibold text-ink">{step?.message?.catalog_id || 'Product catalogue'}</p>
          <div className="mt-2 space-y-1.5">
            {(products.length ? products : ['Product 1']).map((product, index) => (
              <div key={`${typeof product === 'string' ? product : product?.id || index}-${index}`} className="rounded-lg bg-surface-2 px-3 py-2 text-xs text-muted">
                {typeof product === 'string' ? product : product?.title || product?.id || `Product ${index + 1}`}
              </div>
            ))}
          </div>
          <p className="mt-2 text-xs font-bold text-[#128c7e]">{step?.message?.button_label || 'View products'}</p>
        </div>
      </div>
    )
  }
  return <div className={bubbleClass}>{step?.body || 'Your message'}</div>
}

function StepConfig({ step, steps, index, onChange }) {
  const type = blockType(step)
  const message = step?.message || {}
  const replyOptions = useMemo(() => {
    if (type === 'buttons') return (message.buttons || []).map((button, i) => button?.id || `option_${i + 1}`)
    if (type === 'carousel') {
      return (message.cards || []).map((card, i) => card?.button?.id || `card_${i + 1}`)
    }
    if (type === 'catalogue') {
      return (message.products || []).map((product, i) => (typeof product === 'string' ? product : product?.id || `product_${i + 1}`))
    }
    return []
  }, [type, message])

  if (!step) {
    return <p className="px-5 py-10 text-center text-sm text-muted">Select a block to configure it.</p>
  }
  const setMessage = (patch) => onChange({ message: { ...message, ...patch } })
  const setButton = (buttonIndex, patch) => {
    const buttons = [...(message.buttons || [])]
    buttons[buttonIndex] = { ...(buttons[buttonIndex] || {}), ...patch }
    setMessage({ buttons })
  }
  const setCard = (cardIndex, patch) => {
    const cards = [...(message.cards || [])]
    cards[cardIndex] = { ...(cards[cardIndex] || {}), ...patch }
    setMessage({ cards })
  }
  const setRoute = (key, value) => {
    const routes = { ...(step.reply_routes || {}) }
    if (value) routes[key] = value
    else delete routes[key]
    onChange({ reply_routes: routes })
  }

  return (
    <div className="space-y-4 px-5 py-5">
      <Field label="Block key" hint="Used by button routes and condition targets.">
        <input className="input" value={step.key || ''} onChange={(event) => onChange({ key: event.target.value })} />
      </Field>

      {SEND_ACTIONS.has(type) && (
        <>
          <Field label="Message type">
            <select
              className="input"
              value={type}
              onChange={(event) => {
                const next = makeStep(
                  event.target.value,
                  steps.map(() => ({})),
                )
                onChange({ action: 'send_whatsapp', channel: 'whatsapp', message: next.message })
              }}
            >
              <option value="text">Text</option>
              <option value="buttons">Buttons</option>
              <option value="carousel">Carousel</option>
              <option value="catalogue">Catalogue</option>
            </select>
          </Field>
          {type !== 'carousel' && (
            <Field label="Message body">
              <textarea
                className="input min-h-[80px]"
                value={step.body || ''}
                onChange={(event) => onChange({ body: event.target.value })}
              />
            </Field>
          )}
        </>
      )}

      {type === 'buttons' && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold text-ink">Buttons (max 3)</p>
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs"
              disabled={(message.buttons || []).length >= 3}
              onClick={() => setMessage({ buttons: [...(message.buttons || []), { id: `option_${(message.buttons || []).length + 1}`, title: 'Option' }] })}
            >
              <Plus size={14} /> Add
            </button>
          </div>
          {(message.buttons || []).map((button, buttonIndex) => (
            <div key={`button-${buttonIndex}`} className="grid gap-2 rounded-xl border border-line bg-surface-2 p-3 sm:grid-cols-2">
              <Field label="Reply ID">
                <input className="input" value={button?.id || ''} onChange={(event) => setButton(buttonIndex, { id: event.target.value })} />
              </Field>
              <Field label="Title">
                <input className="input" value={button?.title || ''} onChange={(event) => setButton(buttonIndex, { title: event.target.value.slice(0, 20) })} />
              </Field>
              <button
                type="button"
                className="btn-ghost justify-self-start px-2 py-1 text-xs text-rose-600"
                onClick={() => setMessage({ buttons: (message.buttons || []).filter((_, i) => i !== buttonIndex) })}
              >
                <Trash2 size={13} /> Remove
              </button>
            </div>
          ))}
        </div>
      )}

      {type === 'carousel' && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold text-ink">Carousel cards (max 10)</p>
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs"
              disabled={(message.cards || []).length >= 10}
              onClick={() => setMessage({ cards: [...(message.cards || []), { title: `Card ${(message.cards || []).length + 1}`, body: '', button: { id: `card_${(message.cards || []).length + 1}`, title: 'View' } }] })}
            >
              <Plus size={14} /> Add card
            </button>
          </div>
          {(message.cards || []).map((card, cardIndex) => (
            <div key={`card-${cardIndex}`} className="space-y-2 rounded-xl border border-line bg-surface-2 p-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <Field label="Title">
                  <input className="input" value={card?.title || ''} onChange={(event) => setCard(cardIndex, { title: event.target.value })} />
                </Field>
                <Field label="Image URL">
                  <input className="input" value={card?.image_url || ''} onChange={(event) => setCard(cardIndex, { image_url: event.target.value })} />
                </Field>
              </div>
              <Field label="Body">
                <textarea className="input min-h-[64px]" value={card?.body || ''} onChange={(event) => setCard(cardIndex, { body: event.target.value })} />
              </Field>
              <div className="grid gap-2 sm:grid-cols-2">
                <Field label="Button reply ID">
                  <input className="input" value={card?.button?.id || ''} onChange={(event) => setCard(cardIndex, { button: { ...(card?.button || {}), id: event.target.value } })} />
                </Field>
                <Field label="Button title">
                  <input className="input" value={card?.button?.title || ''} onChange={(event) => setCard(cardIndex, { button: { ...(card?.button || {}), title: event.target.value.slice(0, 20) } })} />
                </Field>
              </div>
              <button
                type="button"
                className="btn-ghost px-2 py-1 text-xs text-rose-600"
                onClick={() => setMessage({ cards: (message.cards || []).filter((_, i) => i !== cardIndex) })}
              >
                <Trash2 size={13} /> Remove card
              </button>
            </div>
          ))}
        </div>
      )}

      {type === 'catalogue' && (
        <div className="space-y-3">
          <Field label="Catalogue ID" hint="Use your connected WhatsApp catalogue identifier.">
            <input className="input" value={message.catalog_id || ''} onChange={(event) => setMessage({ catalog_id: event.target.value })} />
          </Field>
          <Field label="Product IDs" hint="Comma-separated retailer IDs. Leave blank to use catalogue sections from the API.">
            <textarea
              className="input min-h-[72px]"
              value={(message.products || []).map((product) => (typeof product === 'string' ? product : product?.id)).join(', ')}
              onChange={(event) =>
                setMessage({
                  products: event.target.value
                    .split(',')
                    .map((value) => value.trim())
                    .filter(Boolean)
                    .map((id) => ({ id, title: id })),
                })
              }
            />
          </Field>
          <Field label="List button label">
            <input className="input" value={message.button_label || ''} onChange={(event) => setMessage({ button_label: event.target.value })} />
          </Field>
        </div>
      )}

      {SEND_ACTIONS.has(type) && (
        <label className="flex items-center gap-2 text-xs font-semibold text-ink">
          <input
            type="checkbox"
            checked={Boolean(step.wait_for_reply)}
            onChange={(event) => onChange({ wait_for_reply: event.target.checked })}
          />
          Pause journey until the customer replies
        </label>
      )}

      {step.wait_for_reply && (
        <div className="space-y-3 rounded-xl border border-primary/20 bg-primary-soft/40 p-3">
          <p className="text-xs font-bold text-ink">Reply routing</p>
          {replyOptions.length === 0 && (
            <p className="text-xs text-muted">Add buttons, cards or products to create reply routes.</p>
          )}
          {replyOptions.map((option) => (
            <TargetSelect
              key={`route-${option}`}
              steps={steps}
              index={index}
              label={`Reply “${option}”`}
              value={step.reply_routes?.[option]}
              onChange={(value) => setRoute(option, value)}
            />
          ))}
          <TargetSelect
            steps={steps}
            index={index}
            label="No match"
            value={step.on_no_match}
            onChange={(value) => onChange({ on_no_match: value })}
          />
        </div>
      )}

      {type === 'wait' && (
        <Field label="Wait (minutes)">
          <input
            type="number"
            min="1"
            className="input"
            value={step.minutes ?? 5}
            onChange={(event) => onChange({ minutes: Number(event.target.value) })}
          />
        </Field>
      )}

      {type === 'branch' && (
        <>
          <Field label="Conditions (JSON)" hint="Matched against lead, contact, deal and customer fields.">
            <textarea
              className="input min-h-[100px] font-mono text-xs"
              value={JSON.stringify(step.conditions || {}, null, 2)}
              onChange={(event) => {
                try {
                  const conditions = JSON.parse(event.target.value)
                  onChange({ conditions })
                } catch {
                  // Keep the last valid value while the user is typing.
                }
              }}
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <TargetSelect steps={steps} index={index} label="On true" value={step.on_true} onChange={(value) => onChange({ on_true: value })} />
            <TargetSelect steps={steps} index={index} label="On false" value={step.on_false} onChange={(value) => onChange({ on_false: value })} />
          </div>
        </>
      )}

      {type === 'handoff' && (
        <Field label="Task subject">
          <input className="input" value={step.subject || ''} onChange={(event) => onChange({ subject: event.target.value })} />
        </Field>
      )}

      {type === 'exit' && (
        <Field label="Exit reason">
          <input className="input" value={step.reason || ''} onChange={(event) => onChange({ reason: event.target.value })} />
        </Field>
      )}
    </div>
  )
}

export default function WhatsAppFlowBuilderPage() {
  const can = useAuth((state) => state.can)
  const [flows, setFlows] = useState([])
  const [draft, setDraft] = useState(null)
  const [steps, setSteps] = useState([])
  const [selected, setSelected] = useState(0)
  const [executions, setExecutions] = useState([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [runOpen, setRunOpen] = useState(false)
  const [leadId, setLeadId] = useState(null)
  const [draggedStep, setDraggedStep] = useState(null)

  const loadFlows = async () => {
    try {
      const { data } = await api.get('/crm/journeys', {
        params: { trigger_event: 'whatsapp_flow', size: 100 },
      })
      setFlows(data.items || [])
    } catch (error) {
      toast.error('Could not load WhatsApp flows', apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadFlows()
  }, [])

  const loadExecutions = async (journeyId) => {
    if (!journeyId) {
      setExecutions([])
      return
    }
    try {
      const { data } = await api.get('/crm/journeys/executions', {
        params: { journey_id: journeyId },
      })
      setExecutions(data || [])
    } catch (error) {
      toast.error('Could not load run history', apiErrorMessage(error))
    }
  }

  const openFlow = async (flow) => {
    try {
      const { data } = await api.get(`/crm/journeys/${flow.id}`)
      setDraft(data)
      setSteps(data.steps || [])
      setSelected(0)
      await loadExecutions(data.id)
    } catch (error) {
      toast.error('Could not open flow', apiErrorMessage(error))
    }
  }

  const newFlow = () => {
    setDraft({ name: '', description: '', status: 'draft', reentry: false, quiet_hours: {}, channel_rules: {} })
    setSteps([makeStep('buttons', [])])
    setSelected(0)
    setExecutions([])
  }

  const addStep = (type, position = steps.length) => {
    setSteps((current) => {
      const next = [...current]
      next.splice(position, 0, makeStep(type, current))
      return next
    })
    setSelected(Math.min(position, steps.length))
  }

  const moveStep = (from, to) => {
    if (from === to || from == null) return
    setSteps((current) => {
      const next = [...current]
      const [moved] = next.splice(from, 1)
      if (!moved) return current
      next.splice(to, 0, moved)
      return next
    })
    setSelected(to)
  }

  const updateStep = (patch) => {
    setSteps((current) => current.map((step, index) => (index === selected ? { ...step, ...patch } : step)))
  }

  const saveFlow = async () => {
    if (!draft?.name) {
      toast.error('Flow name is required')
      return null
    }
    setSaving(true)
    try {
      const payload = {
        name: draft.name,
        description: draft.description || '',
        trigger_event: 'whatsapp_flow',
        status: 'draft',
        steps,
        reentry: Boolean(draft.reentry),
        quiet_hours: draft.quiet_hours || {},
        channel_rules: draft.channel_rules || {},
      }
      const response = draft?.id
        ? await api.patch(`/crm/journeys/${draft.id}`, payload)
        : await api.post('/crm/journeys', payload)
      const saved = response.data
      setDraft(saved)
      setSteps(saved.steps || [])
      await loadFlows()
      toast.success('Flow saved', `Version ${saved.version} is stored as a draft snapshot.`)
      return saved
    } catch (error) {
      toast.error('Could not save flow', apiErrorMessage(error))
      return null
    } finally {
      setSaving(false)
    }
  }

  const publishFlow = async () => {
    const saved = await saveFlow()
    if (!saved) return null
    try {
      const { data } = await api.post(`/crm/journeys/${saved.id}/publish`, {})
      setDraft(data)
      setSteps(data.steps || [])
      await loadFlows()
      toast.success('Flow published', 'The published version is now immutable for running enrollments.')
      return data
    } catch (error) {
      toast.error('Could not publish flow', apiErrorMessage(error))
      return null
    }
  }

  const validateFlow = async () => {
    const saved = await saveFlow()
    if (!saved) return
    try {
      const { data } = await api.post(`/crm/journeys/${saved.id}/validate`, {})
      if (data.valid) toast.success('Flow is valid', 'All blocks and routes are configured correctly.')
      else toast.error('Flow has validation errors', (data.errors || []).join(' · '))
    } catch (error) {
      toast.error('Could not validate flow', apiErrorMessage(error))
    }
  }

  const runFlow = async () => {
    let flow = draft
    if (!flow?.id) {
      toast.error('Save the flow before running it')
      return
    }
    if (flow.status !== 'active') {
      flow = await publishFlow()
      if (!flow) return
    }
    if (!leadId) {
      toast.error('Choose a lead to run the flow against')
      return
    }
    try {
      await api.post(`/crm/journeys/${flow.id}/enroll`, { lead_id: leadId })
      await api.post('/crm/journeys/process', {})
      setRunOpen(false)
      await loadExecutions(flow.id)
      toast.success('Flow started', 'The lead was enrolled and due steps were processed.')
    } catch (error) {
      toast.error('Could not start flow', apiErrorMessage(error))
    }
  }

  const replayExecution = async (executionId) => {
    try {
      await api.post(`/crm/journeys/executions/${executionId}/replay`, {})
      await loadExecutions(draft?.id)
      toast.success('Step queued for replay')
    } catch (error) {
      toast.error('Could not replay step', apiErrorMessage(error))
    }
  }

  if (loading) return <LoadingBlock label="Loading WhatsApp flows…" />

  const selectedStep = steps[selected]

  return (
    <>
      <PageHeader
        eyebrow="Relationships · WhatsApp"
        title="WhatsApp button flow builder"
        description="Design connected-account journeys with drag-and-drop blocks, button replies, carousel cards and catalogue messages."
        actions={
          <>
            {can('crm.journey.update') && (
              <button type="button" className="btn-secondary" onClick={validateFlow} disabled={!draft?.id || saving}>
                <Eye size={15} /> Validate
              </button>
            )}
            {can('crm.journey.update') && (
              <button type="button" className="btn-secondary" onClick={saveFlow} disabled={!draft || saving}>
                {saving ? <Spinner className="h-4 w-4" /> : <Save size={15} />} Save draft
              </button>
            )}
            {can('crm.journey.publish') && (
              <button type="button" className="btn-primary" onClick={publishFlow} disabled={!draft || saving}>
                <Send size={15} /> Publish
              </button>
            )}
          </>
        }
      >
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted">
          <Badge tone={draft?.status === 'active' ? 'positive' : 'neutral'}>{draft?.status || 'new'}</Badge>
          <span>Version {draft?.version || '—'}</span>
          {draft?.published_version && <span>· Published v{draft.published_version}</span>}
        </div>
      </PageHeader>

      <div className="grid gap-5 xl:grid-cols-[280px_minmax(0,1fr)_340px]">
        <SectionCard title="Flows" description="Select a saved WhatsApp flow or start a new one." action={
          <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={newFlow}>
            <Plus size={14} /> New
          </button>
        }>
          <div className="space-y-2 p-3">
            {flows.length === 0 && (
              <EmptyState icon={Workflow} title="No WhatsApp flows yet" description="Create a flow to start building." compact />
            )}
            {flows.map((flow) => (
              <button
                type="button"
                key={flow.id}
                onClick={() => openFlow(flow)}
                className={`w-full rounded-xl border px-3 py-2 text-left transition ${
                  draft?.id === flow.id ? 'border-primary bg-primary-soft' : 'border-line bg-surface hover:bg-surface-2'
                }`}
              >
                <p className="truncate text-sm font-semibold text-ink">{flow.name}</p>
                <p className="mt-1 text-[11px] text-muted">
                  {flow.status} · {flow.steps?.length || 0} blocks · v{flow.version}
                </p>
              </button>
            ))}
          </div>
        </SectionCard>

        <SectionCard
          title="Canvas"
          description="Drag a block from the palette, then reorder or configure it."
          action={
            can('crm.journey.run') && draft?.id ? (
              <button type="button" className="btn-secondary px-3 py-1.5 text-xs" onClick={() => setRunOpen(true)}>
                <Play size={14} /> Test with lead
              </button>
            ) : null
          }
        >
          <div className="grid gap-4 border-b border-line p-4 sm:grid-cols-2 lg:grid-cols-4">
            {BLOCK_TYPES.map((block) => {
              const Icon = block.icon
              return (
                <div
                  key={block.type}
                  draggable
                  onDragStart={(event) => {
                    event.dataTransfer.setData('application/x-wa-block', block.type)
                    event.dataTransfer.effectAllowed = 'copy'
                  }}
                  className="cursor-grab rounded-xl border border-line bg-surface-2 p-3 transition hover:border-primary"
                  title={block.hint}
                >
                  <div className="flex items-center gap-2 text-xs font-bold text-ink">
                    <Icon size={16} className="text-primary" /> {block.label}
                  </div>
                  <p className="mt-1 text-[10px] leading-relaxed text-muted">{block.hint}</p>
                </div>
              )
            })}
          </div>

          <div
            className="min-h-[360px] space-y-3 bg-[radial-gradient(var(--line)_1px,transparent_1px)] bg-[length:18px_18px] p-4"
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault()
              const type = event.dataTransfer.getData('application/x-wa-block')
              const from = event.dataTransfer.getData('application/x-wa-step')
              if (type) addStep(type)
              else if (from !== '') moveStep(Number(from), steps.length)
            }}
          >
            {steps.length === 0 && (
              <div className="flex h-64 items-center justify-center rounded-2xl border border-dashed border-line bg-surface/70 text-sm text-muted">
                Drag blocks here to build your WhatsApp journey
              </div>
            )}
            {steps.map((step, index) => {
              const type = blockType(step)
              const definition = BLOCK_TYPES.find((item) => item.type === type) || BLOCK_TYPES[0]
              const Icon = definition.icon
              return (
                <div
                  key={`${step?.key || 'step'}-${index}`}
                  draggable
                  onDragStart={(event) => {
                    event.dataTransfer.setData('application/x-wa-step', String(index))
                    event.dataTransfer.effectAllowed = 'move'
                    setDraggedStep(index)
                  }}
                  onDragEnd={() => setDraggedStep(null)}
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => {
                    event.preventDefault()
                    const typeFromPalette = event.dataTransfer.getData('application/x-wa-block')
                    const from = event.dataTransfer.getData('application/x-wa-step')
                    if (typeFromPalette) addStep(typeFromPalette, index)
                    else if (from !== '') moveStep(Number(from), index)
                  }}
                  onClick={() => setSelected(index)}
                  className={`group cursor-pointer rounded-2xl border p-3 transition ${
                    selected === index ? 'border-primary bg-primary-soft shadow-sm' : 'border-line bg-surface hover:border-primary/50'
                  } ${draggedStep === index ? 'opacity-50' : ''}`}
                >
                  <div className="flex items-center gap-3">
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary-soft text-primary">
                      <Icon size={16} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-bold text-ink">
                        {index + 1}. {definition.label}
                      </p>
                      <p className="truncate text-[11px] text-muted">
                        {step?.key || 'no key'}
                        {step?.wait_for_reply ? ' · waits for reply' : ''}
                      </p>
                    </div>
                    <div className="flex items-center gap-1 opacity-60 transition group-hover:opacity-100">
                      <button
                        type="button"
                        className="btn-ghost h-7 w-7 px-0"
                        title="Move up"
                        onClick={(event) => {
                          event.stopPropagation()
                          moveStep(index, Math.max(0, index - 1))
                        }}
                      >
                        <ArrowUp size={14} />
                      </button>
                      <button
                        type="button"
                        className="btn-ghost h-7 w-7 px-0"
                        title="Move down"
                        onClick={(event) => {
                          event.stopPropagation()
                          moveStep(index, Math.min(steps.length - 1, index + 1))
                        }}
                      >
                        <ArrowDown size={14} />
                      </button>
                      <button
                        type="button"
                        className="btn-ghost h-7 w-7 px-0 text-rose-600"
                        title="Delete block"
                        onClick={(event) => {
                          event.stopPropagation()
                          setSteps((current) => current.filter((_, currentIndex) => currentIndex !== index))
                          setSelected(Math.max(0, Math.min(index - 1, steps.length - 2)))
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                  <div className="mt-2 border-t border-line pt-2 text-[11px] text-muted">
                    {type === 'text' && (step?.body || 'No message yet')}
                    {type === 'buttons' && `${(step?.message?.buttons || []).length} button(s)`}
                    {type === 'carousel' && `${(step?.message?.cards || []).length} card(s)`}
                    {type === 'catalogue' && `${(step?.message?.products || []).length} product(s)`}
                    {type === 'wait' && `Wait ${step?.minutes || 0} minute(s)`}
                    {type === 'branch' && 'Condition branch'}
                    {type === 'handoff' && (step?.subject || 'Create task')}
                    {type === 'exit' && (step?.reason || 'Exit')}
                  </div>
                </div>
              )
            })}
          </div>
        </SectionCard>

        <div className="space-y-5">
          <SectionCard title="Flow details" description="Name and guardrails for this WhatsApp journey.">
            <div className="space-y-3 px-5 py-5">
              <Field label="Flow name">
                <input
                  className="input"
                  value={draft?.name || ''}
                  onChange={(event) => setDraft((current) => ({ ...(current || {}), name: event.target.value }))}
                />
              </Field>
              <Field label="Description">
                <textarea
                  className="input min-h-[72px]"
                  value={draft?.description || ''}
                  onChange={(event) => setDraft((current) => ({ ...(current || {}), description: event.target.value }))}
                />
              </Field>
              <label className="flex items-center gap-2 text-xs font-semibold text-ink">
                <input
                  type="checkbox"
                  checked={Boolean(draft?.reentry)}
                  onChange={(event) => setDraft((current) => ({ ...(current || {}), reentry: event.target.checked }))}
                />
                Allow re-entry after completion
              </label>
            </div>
          </SectionCard>

          <SectionCard title="Block settings" description={`Configuring block ${selected + 1}`}>
            <StepConfig step={selectedStep} steps={steps} index={selected} onChange={updateStep} />
          </SectionCard>

          <SectionCard title="Message preview" description="How this block appears in WhatsApp.">
            <div className="min-h-[120px] bg-[#e5ddd5]/70 p-4">
              <MessagePreview step={selectedStep} />
            </div>
          </SectionCard>
        </div>
      </div>

      <SectionCard
        className="mt-5"
        title="Run history"
        description="Per-recipient steps, replies, delivery status and failures."
        action={
          draft?.id ? (
            <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={() => loadExecutions(draft.id)}>
              Refresh
            </button>
          ) : null
        }
      >
        {executions.length === 0 ? (
          <EmptyState icon={Workflow} title="No runs yet" description="Publish the flow and test it with a lead." compact />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface-2 text-muted">
                <tr>
                  <th className="px-4 py-2 font-semibold">Step</th>
                  <th className="px-4 py-2 font-semibold">Action</th>
                  <th className="px-4 py-2 font-semibold">Status</th>
                  <th className="px-4 py-2 font-semibold">Reply / result</th>
                  <th className="px-4 py-2 font-semibold">Attempts</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody>
                {executions.map((execution) => (
                  <tr key={execution.id} className="border-t border-line">
                    <td className="px-4 py-2 text-muted">{execution.step_index + 1}</td>
                    <td className="px-4 py-2 font-semibold text-ink">{execution.action}</td>
                    <td className="px-4 py-2"><Badge tone={execution.status === 'completed' ? 'positive' : execution.status === 'failed' || execution.status === 'dead_letter' ? 'danger' : 'warning'}>{execution.status}</Badge></td>
                    <td className="px-4 py-2 text-muted">
                      {execution.result?.reply || execution.result?.status || execution.last_error || '—'}
                    </td>
                    <td className="px-4 py-2 text-muted">{execution.attempt_count}</td>
                    <td className="px-4 py-2">
                      {can('crm.journey.replay') && ['failed', 'dead_letter'].includes(execution.status) && (
                        <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={() => replayExecution(execution.id)}>
                          Replay
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      <Modal
        open={runOpen}
        onClose={() => setRunOpen(false)}
        title="Test WhatsApp flow"
        description="Enroll a lead and process due steps immediately. Consent and a connected WhatsApp account are required for real sends."
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setRunOpen(false)}>Cancel</button>
            <button type="button" className="btn-primary" onClick={runFlow} disabled={!leadId}>
              <Play size={15} /> Run flow
            </button>
          </>
        }
      >
        <Field label="Lead">
          <RemoteSelect lookup="leads" value={leadId} onChange={setLeadId} placeholder="Choose a lead…" allowEmpty={false} />
        </Field>
        <p className="mt-3 text-xs leading-relaxed text-muted">
          Use a lead with WhatsApp opt-in recorded in the consent ledger. Replies received on the connected webhook will resume the journey at the configured branch.
        </p>
      </Modal>
    </>
  )
}
