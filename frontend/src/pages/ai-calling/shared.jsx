import { NavLink, Outlet } from 'react-router-dom'
import {
  Activity,
  BadgeCheck,
  BarChart3,
  Bot,
  ClipboardList,
  FileText,
  History,
  Megaphone,
  PhoneCall,
  Plug,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
  Workflow,
} from 'lucide-react'
import { EmptyState, PageHeader } from '../../components/ui'
import { cn } from '../../lib/format'
import { canNavigate } from '../../lib/nav'
import { useAuth } from '../../store/auth'

export const AI_CALLING_NAV = [
  { label: 'Overview', to: '/ai-calling', icon: Sparkles, permission: 'ai_calling.setting.read', end: true, description: 'Calling readiness, recent performance, and operational activity.' },
  { label: 'Agents', to: '/ai-calling/agents', icon: Bot, permission: 'ai_calling.agent.read', description: 'Create, edit, version, publish, roll back, and test AI agents.' },
  { label: 'Workflows', to: '/ai-calling/workflows', icon: Workflow, permission: 'ai_calling.workflow.read', description: 'Configure conversation steps and conditional branches from reusable templates.' },
  { label: 'Test Calls', to: '/ai-calling/test-calls', icon: BadgeCheck, permission: 'ai_calling.call.dispatch', description: 'Validate agent and version readiness before placing a live call.' },
  { label: 'Campaigns', to: '/ai-calling/campaigns', icon: Megaphone, permission: 'ai_calling.campaign.read', description: 'Queue bulk calling campaigns, add recipients, and control execution.' },
  { label: 'Contacts', to: '/ai-calling/contacts', icon: Users, permission: 'ai_calling.contact.read', description: 'Manage standalone contacts, consent evidence, and CSV imports.' },
  { label: 'Call History', to: '/ai-calling/calls', icon: PhoneCall, permission: 'ai_calling.call.read', description: 'Track live and completed calls with transcript and assessment review.' },
  { label: 'Assessments', to: '/ai-calling/assessments', icon: ClipboardList, permission: 'ai_calling.assessment.read', description: 'Review evidence-backed call outcomes and human approvals.' },
  { label: 'Providers', to: '/ai-calling/providers', icon: Plug, permission: 'ai_calling.providerconnection.read', description: 'Configure encrypted Gemini and Twilio credentials.' },
  { label: 'CRM Integration', to: '/ai-calling/integration', icon: Activity, permission: 'ai_calling.integration.read', description: 'Configure CRM auto-dial, automation policies, and follow-up tasks.' },
  { label: 'Consent & Suppression', to: '/ai-calling/consent', icon: ShieldCheck, permission: 'ai_calling.suppression.read', description: 'Manage do-not-call records, opt-outs, retention, and review thresholds.' },
  { label: 'Usage', to: '/ai-calling/usage', icon: BarChart3, permission: 'ai_calling.call.read', description: 'Duration, connection, assessment, and per-agent usage reporting.' },
  { label: 'Audit', to: '/ai-calling/audit', icon: History, permission: 'ai_calling.audit.read', description: 'Trace configuration, publishing, dispatch, and review activity.' },
]

export function AiCallingLayout() {
  const auth = useAuth()
  const items = AI_CALLING_NAV.filter((item) => canNavigate(item, auth))
  return (
    <div data-testid="ai-calling-shell">
      <nav
        aria-label="AI Calling sections"
        className="mb-6 flex gap-1 overflow-x-auto rounded-2xl border border-line bg-surface-2 p-1.5"
      >
        {items.map((item) => {
          const Icon = item.icon
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  'inline-flex shrink-0 items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold transition',
                  isActive
                    ? 'bg-surface text-ink shadow-sm ring-1 ring-line'
                    : 'text-muted hover:bg-surface/70 hover:text-ink',
                )
              }
            >
              <Icon size={14} />
              {item.label}
            </NavLink>
          )
        })}
      </nav>
      <Outlet />
    </div>
  )
}

export function CallingPageHeader({ title, description, onRefresh, refreshing = false, actions }) {
  const refreshButton = onRefresh ? (
    <button type="button" className="btn-secondary" onClick={() => void onRefresh()} disabled={refreshing}>
      <RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} />
      Refresh
    </button>
  ) : null
  return (
    <PageHeader
      eyebrow="AI Calling"
      title={title}
      description={description}
      actions={actions || refreshButton}
    />
  )
}

export function RequestError({ children }) {
  if (!children) return null
  return (
    <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
      {children}
    </p>
  )
}

export function Notice({ tone = 'info', children }) {
  const tones = {
    info: 'border-sky-200 bg-sky-50 text-sky-900',
    warning: 'border-amber-200 bg-amber-50 text-amber-950',
    positive: 'border-emerald-200 bg-emerald-50 text-emerald-900',
    danger: 'border-rose-200 bg-rose-50 text-rose-900',
  }
  if (!children) return null
  return (
    <div role="status" className={cn('mb-4 rounded-xl border px-3 py-2.5 text-xs leading-relaxed', tones[tone] || tones.info)}>
      {children}
    </div>
  )
}

export function MetricCard({ label, value, hint }) {
  return (
    <div className="card p-5">
      <p className="text-[10px] font-bold uppercase tracking-wider text-muted">{label}</p>
      <p className="mt-1 text-xl font-bold text-ink">{value}</p>
      {hint && <p className="mt-1 text-[11px] text-muted">{hint}</p>}
    </div>
  )
}

export function DataTable({ columns, children }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-line text-left text-sm">
        <thead className="bg-surface-2 text-[10px] font-bold uppercase tracking-wider text-muted">
          <tr>
            {columns.map((column) => (
              <th key={column} className="whitespace-nowrap px-5 py-3">{column}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">{children}</tbody>
      </table>
    </div>
  )
}

export function InlineEmpty({ title, description, icon = FileText }) {
  return <EmptyState compact icon={icon} title={title} description={description} />
}

export function SettingsLinkCard() {
  return (
    <div className="card flex items-center gap-3 p-4 text-sm">
      <Settings2 size={18} className="text-primary" />
      <span className="text-muted">Configuration changes are tenant-scoped and recorded in the AI Calling audit trail.</span>
    </div>
  )
}

export const AI_CALLING_PROVIDER_LABEL = {
  twilio: 'Twilio',
  sandbox: 'Sandbox',
}
