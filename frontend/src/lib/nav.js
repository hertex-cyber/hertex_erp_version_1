import {
  Activity,
  BadgeIndianRupee,
  BadgeCheck,
  BarChart3,
  Bell,
  Bot,
  BookOpen,
  Boxes,
  BriefcaseBusiness,
  Building2,
  CalendarCheck,
  CalendarDays,
  CalendarRange,
  ClipboardList,
  ClipboardCheck,
  Clock3,
  Contact,
  CreditCard,
  Database,
  FileText,
  Flag,
  FolderKanban,
  GitBranch,
  GitPullRequest,
  Handshake,
  History,
  Inbox,
  Landmark,
  Layers,
  LayoutDashboard,
  LifeBuoy,
  ListChecks,
  Map,
  Megaphone,
  MessageSquare,
  Paperclip,
  Monitor,
  Package,
  PhoneCall,
  Plug,
  Receipt,
  Send,
  Settings,
  ShieldAlert,
  ShieldCheck,
  ShoppingBag,
  SlidersHorizontal,
  ShoppingCart,
  Sparkles,
  Target,
  Timer,
  Truck,
  Upload,
  UserRound,
  Users,
  Warehouse,
  Wallet,
  Workflow,
} from 'lucide-react'

const MENU_PREFIXES = [
  ['/assistant', 'assistant'],
  ['/crm', 'crm'],
  ['/ai-calling', 'ai_calling'],
  ['/sales', 'sales'],
  ['/pos', 'pos'],
  ['/inventory', 'inventory'],
  ['/warehouse', 'warehouse'],
  ['/procurement', 'procurement'],
  ['/finance', 'finance'],
  ['/hr', 'hr'],
  ['/projects', 'projects'],
  ['/support', 'support'],
  ['/marketing', 'marketing'],
  ['/settings', 'settings'],
]

const MENU_FEATURES = {
  projects: 'features.module.projects.enabled',
  pos: 'features.module.pos.enabled',
  support: 'features.module.support.enabled',
  marketing: 'features.module.marketing.enabled',
  ai_calling: 'features.module.ai_calling.enabled',
}

const ACCESS_OVERRIDES = {
  '/settings/organisation': { menu: 'settings', permission: 'settings.setting.read' },
  '/settings/localisation': { menu: 'settings', permission: 'settings.setting.read' },
  '/settings/modules': { menu: 'settings', permission: 'settings.setting.read' },
  '/settings/security': { menu: null },
  '/settings/sequences': { menu: 'settings', permission: 'settings.sequence.read' },
  '/projects': { menu: 'projects' },
  '/projects/tasks': { menu: 'projects', permission: 'projects.workitem.read' },
  '/procurement/ocr-inbox': { menu: 'procurement', permission: 'procurement.vendorinvoice.read' },
}

export function menuForPath(path = '') {
  const normalized = path.split('?')[0]
  const match = MENU_PREFIXES.find(([prefix]) => normalized === prefix || normalized.startsWith(`${prefix}/`))
  return match?.[1] ?? 'dashboard'
}

export function featureForMenu(menu) {
  return MENU_FEATURES[menu] ?? null
}

export function navLabel(item, auth) {
  if (item?.to === '/' && auth?.can && !auth.can('analytics.dashboard.read')) return 'My workspace'
  return item?.label
}

export function canNavigate(item, auth) {
  if (!item) return true
  if (item.feature && auth.hasFeature?.(item.feature) === false) return false
  if (item.menu && auth.canMenu?.(item.menu) === false) return false
  if (item.permission && auth.can?.(item.permission) === false) return false
  return true
}

export function filterNavGroups(groups, auth) {
  return groups
    .map((group) => ({ ...group, items: group.items.filter((item) => canNavigate(item, auth)) }))
    .filter((group) => group.items.length)
}

export function describePath(path = '') {
  const normalized = path.split('?')[0].replace(/\/+$/, '') || '/'
  const items = NAV_GROUPS.flatMap((group) => group.items)
  const exact = items.find((item) => item.to.split('?')[0].replace(/\/+$/, '') === normalized)
  if (exact) return exact
  if (ACCESS_OVERRIDES[normalized]) {
    const override = ACCESS_OVERRIDES[normalized]
    const menu = 'menu' in override ? override.menu : menuForPath(normalized)
    return {
      to: normalized,
      menu,
      permission: override.permission ?? null,
      feature: override.feature ?? (menu ? featureForMenu(menu) : null),
    }
  }
  const prefixes = items
    .filter((item) => {
      const prefix = item.to.split('?')[0].replace(/\/+$/, '')
      return normalized.startsWith(`${prefix}/`)
    })
    .sort((left, right) => right.to.length - left.to.length)
  return prefixes[0] ?? null
}

const RAW_NAV_GROUPS = [
  {
    label: 'Overview',
    items: [
      { label: 'Command centre', to: '/', icon: LayoutDashboard, end: true },
      { label: 'AI assistant', to: '/assistant', icon: Sparkles, permission: 'ai.assistant.use' },
    ],
  },
  {
    label: 'AI Calling',
    items: [
      { label: 'AI Calling overview', to: '/ai-calling', icon: Sparkles, permission: 'ai_calling.setting.read' },
      { label: 'AI agents', to: '/ai-calling/agents', icon: Bot, permission: 'ai_calling.agent.read' },
      { label: 'Calling workflows', to: '/ai-calling/workflows', icon: Workflow, permission: 'ai_calling.workflow.read' },
      { label: 'Test calls', to: '/ai-calling/test-calls', icon: BadgeCheck, permission: 'ai_calling.call.dispatch' },
      { label: 'Calling campaigns', to: '/ai-calling/campaigns', icon: Megaphone, permission: 'ai_calling.campaign.read' },
      { label: 'Calling contacts', to: '/ai-calling/contacts', icon: Users, permission: 'ai_calling.contact.read' },
      { label: 'Call history', to: '/ai-calling/calls', icon: PhoneCall, permission: 'ai_calling.call.read' },
      { label: 'Call assessments', to: '/ai-calling/assessments', icon: ClipboardList, permission: 'ai_calling.assessment.read' },
      { label: 'Voice providers', to: '/ai-calling/providers', icon: Plug, permission: 'ai_calling.providerconnection.read' },
      { label: 'CRM integration', to: '/ai-calling/integration', icon: Activity, permission: 'ai_calling.integration.read' },
      { label: 'Consent & suppression', to: '/ai-calling/consent', icon: ShieldCheck, permission: 'ai_calling.suppression.read' },
      { label: 'AI Calling usage', to: '/ai-calling/usage', icon: BarChart3, permission: 'ai_calling.call.read' },
      { label: 'AI Calling audit', to: '/ai-calling/audit', icon: History, permission: 'ai_calling.audit.read' },
    ],
  },
  {
    label: 'Relationships',
    items: [
      { label: 'Companies', to: '/crm/companies', icon: Building2, permission: 'crm.company.read' },
      { label: 'Contacts', to: '/crm/contacts', icon: Contact, permission: 'crm.contact.read' },
      { label: 'Leads', to: '/crm/leads', icon: Target, permission: 'crm.lead.read' },
      { label: 'Deals', to: '/crm/deals', icon: Handshake, permission: 'crm.deal.read' },
      { label: 'Activities', to: '/crm/activities', icon: Activity, permission: 'crm.activity.read' },
      { label: 'Unified inbox', to: '/crm/inbox', icon: Inbox, permission: 'crm.inbox.read' },
      { label: 'Calls', to: '/crm/calls', icon: MessageSquare, permission: 'crm.call.read' },
      { label: 'AI call assessments', to: '/crm/call-assessments', icon: Sparkles, permission: 'crm.call.read' },
      { label: 'Social accounts', to: '/crm/social/accounts', icon: Send, permission: 'crm.socialaccount.read' },
      { label: 'Social posts', to: '/crm/social/posts', icon: Megaphone, permission: 'crm.socialpost.read' },
      { label: 'Pipeline report', to: '/crm/pipeline-report', icon: BarChart3, permission: 'crm.report.read' },
      { label: 'Pipeline board', to: '/crm/pipeline', icon: Handshake, permission: 'crm.deal.read' },
      { label: 'Pipeline configuration', to: '/crm/pipeline-config', icon: SlidersHorizontal, permission: 'crm.stage.read' },
      { label: 'Activity work queue', to: '/crm/work-queue', icon: ListChecks, permission: 'crm.activity.read' },
      { label: 'Duplicates', to: '/crm/duplicates', icon: Layers, permission: 'crm.lead.read' },
      { label: 'Consent ledger', to: '/crm/consent', icon: ShieldCheck, permission: 'crm.consent.read' },
      { label: 'CRM reports', to: '/crm/reports', icon: BarChart3, permission: 'crm.report.read' },
      { label: 'Attribution & ROI', to: '/crm/attribution', icon: BarChart3, permission: 'crm.attribution.read' },
      { label: 'CRM operations', to: '/crm/operations', icon: ShieldCheck, permission: 'crm.report.read' },
      { label: 'Routing pools', to: '/crm/routing', icon: Map, permission: 'crm.routing.configure' },
      { label: 'Forecasting', to: '/crm/forecast', icon: Target, permission: 'crm.forecast.read' },
      { label: 'Lead qualification', to: '/crm/qualification', icon: Sparkles, permission: 'crm.qualification.read' },
      { label: 'Lifecycle stages', to: '/crm/lifecycle', icon: Workflow, permission: 'crm.customer360.read' },
      { label: 'Territories', to: '/crm/territories', icon: Map, permission: 'crm.territory.read' },
      { label: 'Quotas', to: '/crm/quotas', icon: Target, permission: 'crm.quota.read' },
      { label: 'Commission rules', to: '/crm/commission-rules', icon: BadgeIndianRupee, permission: 'crm.commissionrule.read' },
      { label: 'Commissions', to: '/crm/commissions', icon: Wallet, permission: 'crm.commission.read' },
      { label: 'Customer journeys', to: '/crm/journeys', icon: Workflow, permission: 'crm.journey.read' },
      { label: 'WhatsApp flow builder', to: '/crm/whatsapp-flows', icon: GitBranch, permission: 'crm.journey.read' },
      { label: 'Journey enrollments', to: '/crm/journey-enrollments', icon: Workflow, permission: 'crm.journeyenrollment.read' },
      { label: 'Email events', to: '/crm/email-events', icon: Send, permission: 'crm.email.read' },
    ],
  },
  {
    label: 'Sell',
    items: [
      { label: 'Sales orders', to: '/sales/orders', icon: ShoppingBag, permission: 'sales.salesorder.read' },
      { label: 'Customers', to: '/sales/customers', icon: Users, permission: 'sales.customer.read' },
      { label: 'Delivery challans', to: '/sales/delivery-challans', icon: Truck, permission: 'sales.deliverychallan.read' },
      { label: 'Point of sale', to: '/pos', icon: Monitor, permission: 'pos.sale.read' },
    ],
  },
  {
    label: 'Inventory',
    items: [
      { label: 'Products', to: '/inventory/products', icon: Package, permission: 'inventory.product.read' },
      { label: 'Categories', to: '/inventory/categories', icon: Boxes, permission: 'inventory.category.read' },
      { label: 'Stock on hand', to: '/inventory/stock', icon: BarChart3, permission: 'inventory.product.read' },
      { label: 'Stock movements', to: '/inventory/stock-moves', icon: Activity, permission: 'inventory.stockmove.read' },
      { label: 'Warehouses', to: '/warehouse/warehouses', icon: Warehouse, permission: 'warehouse.warehouse.read' },
      { label: 'Bins', to: '/warehouse/bins', icon: Database, permission: 'warehouse.bin.read' },
    ],
  },
  {
    label: 'Buy',
    items: [
      { label: 'Vendors', to: '/procurement/vendors', icon: Building2, permission: 'procurement.vendor.read' },
      { label: 'Requisitions', to: '/procurement/requisitions', icon: ClipboardList, permission: 'procurement.requisition.read' },
      { label: 'Purchase orders', to: '/procurement/purchase-orders', icon: ShoppingCart, permission: 'procurement.purchaseorder.read' },
      { label: 'Vendor invoices', to: '/procurement/vendor-invoices', icon: Receipt, permission: 'procurement.vendorinvoice.read' },
    ],
  },
  {
    label: 'Money',
    items: [
      { label: 'Finance overview', to: '/finance', icon: LayoutDashboard, permission: 'finance.report.read' },
      { label: 'Invoices', to: '/finance/invoices', icon: FileText, permission: 'finance.invoice.read' },
      { label: 'Payments', to: '/finance/payments', icon: CreditCard, permission: 'finance.payment.read' },
      { label: 'Vendor payments', to: '/finance/vendor-payments', icon: CreditCard, permission: 'finance.payment.read' },
      { label: 'Approval queue', to: '/finance/approvals', icon: ClipboardCheck, permission: 'finance.approval.read' },
      { label: 'Bank reconciliation', to: '/finance/bank-reconciliation', icon: Landmark, permission: 'finance.banktransaction.read' },
      { label: 'GST configuration', to: '/finance/gst', icon: BadgeIndianRupee, permission: 'finance.taxregistration.read' },
      { label: 'Chart of accounts', to: '/finance/accounts', icon: BookOpen, permission: 'finance.account.read' },
      { label: 'Account groups', to: '/finance/account-groups', icon: BookOpen, permission: 'finance.account.read' },
      { label: 'Journal entries', to: '/finance/journal-entries', icon: BookOpen, permission: 'finance.journalentry.read' },
      { label: 'Financial periods', to: '/finance/periods', icon: CalendarDays, permission: 'finance.fiscalperiod.read' },
      { label: 'Bank accounts', to: '/finance/bank-accounts', icon: Landmark, permission: 'finance.bankaccount.read' },
      { label: 'Financial reports', to: '/finance/reports', icon: BarChart3, permission: 'finance.report.read' },
      { label: 'Extended reports', to: '/finance/reports/extended', icon: BarChart3, permission: 'finance.report.read' },
      { label: 'Fixed assets', to: '/finance/assets', icon: BriefcaseBusiness, permission: 'finance.asset.read' },
      { label: 'Dimensions', to: '/finance/dimensions', icon: Layers, permission: 'finance.legalentity.read' },
      { label: 'Consolidation', to: '/finance/consolidation', icon: GitBranch, permission: 'finance.intercompany.read' },
      { label: 'Budgets', to: '/finance/budgets', icon: Wallet, permission: 'finance.budget.read' },
      { label: 'Bank feeds', to: '/finance/bank-feeds', icon: Landmark, permission: 'finance.bankfeed.read' },
      { label: 'OCR inbox', to: '/finance/ocr-inbox', icon: Receipt, permission: 'procurement.vendorinvoice.read' },
      { label: 'External integrations', to: '/finance/external-integrations', icon: ShieldCheck, permission: 'integrations.channel.manage' },
      { label: 'Statutory filings', to: '/finance/statutory', icon: BadgeIndianRupee, permission: 'finance.gstreturn.read' },
      { label: 'Control plane', to: '/finance/control-plane', icon: ShieldCheck, permission: 'finance.financeaudit.read' },
    ],
  },
  {
    label: 'People',
    items: [
      { label: 'Employees', to: '/hr/employees', icon: UserRound, permission: 'hr.employee.read' },
      { label: 'My self-service', to: '/hr/ess', icon: UserRound, permission: 'hr.ess.use' },
      { label: 'Team approvals', to: '/hr/mss', icon: Users, permission: 'hr.mss.use' },
      { label: 'Departments', to: '/hr/departments', icon: Building2, permission: 'hr.department.read' },
      { label: 'Positions & org chart', to: '/hr/positions', icon: GitBranch, permission: 'hr.position.read' },
      { label: 'Tax declarations', to: '/hr/tax-declarations', icon: FileText, permission: 'hr.taxdeclaration.read' },
      { label: 'Attendance', to: '/hr/attendance', icon: CalendarCheck, permission: 'hr.attendance.read' },
      { label: 'Shifts & holidays', to: '/hr/shifts', icon: CalendarCheck, permission: 'hr.attendance.read' },
      { label: 'Leave requests', to: '/hr/leave', icon: CalendarDays, permission: 'hr.leaverequest.read' },
      { label: 'Leave administration', to: '/hr/leave-admin', icon: CalendarDays, permission: 'hr.leavepolicy.read' },
      { label: 'Payroll', to: '/hr/payroll', icon: Wallet, permission: 'hr.payrollrun.read' },
      { label: 'Payslips', to: '/hr/payslips', icon: FileText, permission: 'hr.payslip.read' },
      { label: 'Hiring pipeline', to: '/hr/recruitment', icon: BriefcaseBusiness, permission: 'hr.recruitment.read' },
      { label: 'Recruitment operations', to: '/hr/recruitment-ops', icon: BriefcaseBusiness, permission: 'hr.recruitment.read' },
      { label: 'Compliance', to: '/hr/compliance', icon: ShieldCheck, permission: 'hr.compliancereport.read' },
      { label: 'Statutory registers', to: '/hr/statutory-registers', icon: ShieldCheck, permission: 'hr.compliance.read' },
      { label: 'Statutory rules', to: '/hr/statutory-rules', icon: FileText, permission: 'hr.statutoryruleset.read' },
      { label: 'HR reports', to: '/hr/reports', icon: BarChart3, permission: 'hr.employee.read' },
      { label: 'Enterprise HCM', to: '/hr/hcm', icon: Target, permission: 'hr.reviewcycle.read' },
      { label: 'HR outbox', to: '/hr/outbox', icon: ClipboardList, permission: 'hr.outbox.read' },
    ],
  },
  {
    label: 'Project delivery',
    items: [
      { label: 'Projects', to: '/projects/projects', icon: FolderKanban, permission: 'projects.project.read' },
      { label: 'My timeline', to: '/projects/my-timeline', icon: CalendarRange, permission: 'projects.project.read' },
      { label: 'Work items', to: '/projects/work-items', icon: ListChecks, permission: 'projects.workitem.read' },
      { label: 'Backlog', to: '/projects/backlog', icon: ClipboardList, permission: 'projects.workitem.read' },
      { label: 'Gantt & baselines', to: '/projects/gantt', icon: CalendarRange, permission: 'projects.schedule.read' },
      { label: 'Board', to: '/projects/board', icon: LayoutDashboard, permission: 'projects.board.read' },
      { label: 'Boards', to: '/projects/boards', icon: Layers, permission: 'projects.board.read' },
      { label: 'Board columns', to: '/projects/board-columns', icon: ClipboardList, permission: 'projects.boardcolumn.read' },
      { label: 'Sprints', to: '/projects/sprints', icon: Timer, permission: 'projects.sprint.read' },
      { label: 'Milestones', to: '/projects/milestones', icon: Flag, permission: 'projects.milestone.read' },
      { label: 'Dependencies', to: '/projects/dependencies', icon: GitBranch, permission: 'projects.dependency.read' },
      { label: 'Work item links', to: '/projects/work-item-links', icon: GitBranch, permission: 'projects.workitemlink.read' },
      { label: 'Releases', to: '/projects/releases', icon: Package, permission: 'projects.release.read' },
      { label: 'Retrospectives', to: '/projects/retrospectives', icon: BookOpen, permission: 'projects.retrospective.read' },
      { label: 'Baselines', to: '/projects/baselines', icon: Map, permission: 'projects.baseline.read' },
      { label: 'Baseline snapshots', to: '/projects/baseline-snapshots', icon: Database, permission: 'projects.baselinesnapshot.read' },
      { label: 'Project reports', to: '/projects/reports', icon: BarChart3, permission: 'projects.report.read' },
    ],
  },
  {
    label: 'Project planning',
    items: [
      { label: 'Portfolios', to: '/projects/portfolios', icon: BriefcaseBusiness, permission: 'projects.portfolio.read' },
      { label: 'Programs', to: '/projects/programs', icon: Boxes, permission: 'projects.program.read' },
      { label: 'Phases', to: '/projects/phases', icon: Layers, permission: 'projects.phase.read' },
      { label: 'Goals & OKRs', to: '/projects/goals', icon: Target, permission: 'projects.goal.read' },
      { label: 'Status updates', to: '/projects/status-updates', icon: FileText, permission: 'projects.statusupdate.read' },
      { label: 'Decision log', to: '/projects/decisions', icon: BookOpen, permission: 'projects.decision.read' },
      { label: 'Intake requests', to: '/projects/intake', icon: Inbox, permission: 'projects.project.create' },
    ],
  },
  {
    label: 'Project finance',
    items: [
      { label: 'Time entries', to: '/projects/time-entries', icon: Clock3, permission: 'projects.timeentry.read' },
      { label: 'Timesheets', to: '/projects/timesheets', icon: CalendarCheck, permission: 'projects.timesheet.read' },
      { label: 'Timesheet entries', to: '/projects/timesheet-entries', icon: ClipboardList, permission: 'projects.timesheetentry.read' },
      { label: 'Expenses', to: '/projects/expenses', icon: Receipt, permission: 'projects.expense.read' },
      { label: 'Cost ledger', to: '/projects/cost-entries', icon: Wallet, permission: 'projects.costentry.read' },
      { label: 'Billing runs', to: '/projects/billing-runs', icon: BadgeIndianRupee, permission: 'projects.billingrun.read' },
      { label: 'Billing lines', to: '/projects/billing-lines', icon: Receipt, permission: 'projects.billingline.read' },
      { label: 'Invoice links', to: '/projects/invoice-links', icon: FileText, permission: 'projects.invoicelink.read' },
      { label: 'Budgets', to: '/projects/budgets', icon: Wallet, permission: 'projects.budget.read' },
      { label: 'Budget revisions', to: '/projects/budget-revisions', icon: GitPullRequest, permission: 'projects.budgetrevision.read' },
    ],
  },
  {
    label: 'Project resources',
    items: [
      { label: 'Resource roles', to: '/projects/resource-roles', icon: Users, permission: 'projects.resourcerole.read' },
      { label: 'Employee skills', to: '/projects/employee-skills', icon: Users, permission: 'projects.employeeskill.read' },
      { label: 'Resource bookings', to: '/projects/bookings', icon: CalendarCheck, permission: 'projects.booking.read' },
      { label: 'Capacity calendars', to: '/projects/capacity', icon: CalendarDays, permission: 'projects.capacitycalendar.read' },
      { label: 'Capacity detail', to: '/projects/capacity-calendars', icon: CalendarRange, permission: 'projects.capacitycalendar.read' },
      { label: 'Workload', to: '/projects/workload', icon: BarChart3, permission: 'projects.workload.read' },
      { label: 'Workload snapshots', to: '/projects/workload-snapshots', icon: Database, permission: 'projects.workload.read' },
    ],
  },
  {
    label: 'Project governance',
    items: [
      { label: 'Risk register', to: '/projects/risks', icon: ShieldAlert, permission: 'projects.risk.read' },
      { label: 'Issues', to: '/projects/issues', icon: Activity, permission: 'projects.issue.read' },
      { label: 'Change requests', to: '/projects/change-requests', icon: GitBranch, permission: 'projects.changerequest.read' },
      { label: 'Approvals register', to: '/projects/approvals', icon: ClipboardCheck, permission: 'projects.approval.read' },
    ],
  },
  {
    label: 'Project configuration',
    items: [
      { label: 'Labels', to: '/projects/labels', icon: Layers, permission: 'projects.label.read' },
      { label: 'Custom fields', to: '/projects/custom-fields', icon: SlidersHorizontal, permission: 'projects.customfield.read' },
      { label: 'Field values', to: '/projects/field-values', icon: Database, permission: 'projects.fieldvalue.read' },
      { label: 'Workflows', to: '/projects/workflows', icon: Workflow, permission: 'projects.workflow.read' },
      { label: 'Transitions', to: '/projects/transitions', icon: GitBranch, permission: 'projects.transition.read' },
      { label: 'Templates', to: '/projects/templates', icon: BookOpen, permission: 'projects.template.read' },
      { label: 'Integrations', to: '/projects/integrations', icon: GitBranch, permission: 'projects.integration.read' },
      { label: 'Imports', to: '/projects/imports', icon: Upload, permission: 'projects.import.read' },
      { label: 'Import batches', to: '/projects/import-batches', icon: Database, permission: 'projects.importbatch.read' },
    ],
  },
  {
    label: 'Project collaboration',
    items: [
      { label: 'Comments', to: '/projects/comments', icon: MessageSquare, permission: 'projects.comment.read' },
      { label: 'Attachments', to: '/projects/attachments', icon: Paperclip, permission: 'projects.attachment.read' },
      { label: 'Activity log', to: '/projects/activity', icon: Activity, permission: 'projects.activity.read' },
      { label: 'Notifications', to: '/projects/notifications', icon: Bell, permission: 'projects.comment.create' },
    ],
  },
  {
    label: 'Project intelligence',
    items: [
      { label: 'AI signals', to: '/projects/ai-signals', icon: Sparkles, permission: 'projects.aisignal.read' },
      { label: 'AI actions', to: '/projects/ai-actions', icon: Sparkles, permission: 'projects.aiaction.read' },
      { label: 'AI governance report', to: '/projects/reports?report=ai_governance', icon: BarChart3, permission: 'projects.report.read' },
      { label: 'Automation rules', to: '/projects/automation-rules', icon: Workflow, permission: 'projects.automation.read' },
      { label: 'Automation runs', to: '/projects/automation-runs', icon: Workflow, permission: 'projects.automationrun.read' },
      { label: 'Event outbox', to: '/projects/outbox', icon: Inbox, permission: 'projects.outbox.read' },
    ],
  },
  {
    label: 'Operations',
    items: [
      { label: 'Support desk', to: '/support', icon: LifeBuoy, permission: 'support.ticket.read' },
    ],
  },
  {
    label: 'Growth',
    items: [
      { label: 'Campaigns', to: '/marketing/campaigns', icon: Megaphone, permission: 'marketing.campaign.read' },
      { label: 'Segments', to: '/marketing/segments', icon: Users, permission: 'marketing.segment.read' },
      { label: 'Campaign sends', to: '/marketing/sends', icon: Send, permission: 'marketing.campaignsend.read' },
      { label: 'WhatsApp automation', to: '/marketing/whatsapp', icon: MessageSquare, permission: 'marketing.whatsapp.account.read', feature: 'features.module.marketing.whatsapp.enabled' },
    ],
  },
  {
    label: 'Workspace',
    items: [
      { label: 'Settings', to: '/settings', icon: Settings, permission: 'settings.setting.read' },
      { label: 'All settings', to: '/settings/values', icon: SlidersHorizontal, permission: 'settings.setting.read' },
      { label: 'Number sequences', to: '/settings/numbering', icon: BadgeIndianRupee, permission: 'settings.sequence.read' },
      { label: 'Numbering gaps', to: '/settings/numbering/gaps', icon: FileText, permission: 'system.audit.read' },
      { label: 'Offline blocks', to: '/settings/numbering/blocks', icon: Boxes, permission: 'settings.sequence.read' },
      { label: 'Secrets', to: '/settings/secrets', icon: ShieldAlert, permission: 'settings.secret.manage' },
      { label: 'Change history', to: '/settings/history', icon: Clock3, permission: 'system.audit.read' },
      { label: 'Team', to: '/settings/users', icon: Users, permission: 'system.user.manage' },
      { label: 'Roles & access', to: '/settings/roles', icon: ShieldCheck, permission: 'system.role.manage' },
    ],
  },
]

export const NAV_GROUPS = RAW_NAV_GROUPS.map((group) => ({
  ...group,
  items: group.items.map((item) => {
    const menu = item.menu ?? menuForPath(item.to)
    return { ...item, menu, feature: item.feature ?? featureForMenu(menu) }
  }),
}))

/* Two-tier navigation: top-level domain tabs map to scoped, collapsible sidebar sections.
 * Sections list the preferred order; any item not listed falls through to a "More" section,
 * so adding a new route never hides it from the navigation. */
const DOMAIN_DEFINITIONS = [
  {
    key: 'overview',
    label: 'Overview',
    tabLabel: 'Home',
    icon: LayoutDashboard,
    groups: ['Overview'],
    landing: '/',
    sections: [],
  },
  {
    key: 'crm',
    label: 'CRM',
    tabLabel: 'CRM',
    icon: Handshake,
    groups: ['Relationships'],
    landing: '/crm/leads',
    sections: [
      {
        label: 'Pipeline & contacts',
        paths: [
          '/crm/leads', '/crm/deals', '/crm/companies', '/crm/contacts',
          '/crm/pipeline', '/crm/activities', '/crm/inbox', '/crm/calls',
          '/crm/work-queue', '/crm/duplicates',
        ],
      },
      {
        label: 'Journeys & messaging',
        paths: [
          '/crm/journeys', '/crm/whatsapp-flows', '/crm/journey-enrollments',
          '/crm/email-events', '/crm/consent', '/crm/social/accounts',
          '/crm/social/posts', '/crm/call-assessments',
        ],
      },
      {
        label: 'Reports & revenue',
        paths: [
          '/crm/pipeline-report', '/crm/reports', '/crm/attribution',
          '/crm/forecast', '/crm/pipeline-config', '/crm/qualification',
          '/crm/lifecycle', '/crm/routing', '/crm/territories', '/crm/quotas',
          '/crm/commission-rules', '/crm/commissions', '/crm/operations',
        ],
      },
    ],
  },
  {
    key: 'sell',
    label: 'Sell',
    tabLabel: 'Sell',
    icon: ShoppingBag,
    groups: ['Sell'],
    landing: '/sales/orders',
    sections: [],
  },
  {
    key: 'inventory',
    label: 'Inventory & stock',
    tabLabel: 'Inventory',
    icon: Package,
    groups: ['Inventory'],
    landing: '/inventory/products',
    sections: [],
  },
  {
    key: 'buy',
    label: 'Procurement',
    tabLabel: 'Buy',
    icon: ShoppingCart,
    groups: ['Buy'],
    landing: '/procurement/vendors',
    sections: [],
  },
  {
    key: 'finance',
    label: 'Finance',
    tabLabel: 'Finance',
    icon: Landmark,
    groups: ['Money'],
    landing: '/finance',
    sections: [
      {
        label: 'Daily finance',
        paths: [
          '/finance', '/finance/invoices', '/finance/payments',
          '/finance/vendor-payments', '/finance/approvals',
          '/finance/bank-reconciliation', '/finance/ocr-inbox',
        ],
      },
      {
        label: 'Accounting & tax',
        paths: [
          '/finance/accounts', '/finance/account-groups', '/finance/journal-entries',
          '/finance/periods', '/finance/gst', '/finance/bank-accounts',
        ],
      },
      {
        label: 'Reports & control',
        paths: [
          '/finance/reports', '/finance/reports/extended', '/finance/assets',
          '/finance/budgets', '/finance/dimensions', '/finance/consolidation',
          '/finance/bank-feeds', '/finance/external-integrations',
          '/finance/statutory', '/finance/control-plane',
        ],
      },
    ],
  },
  {
    key: 'people',
    label: 'People & HR',
    tabLabel: 'People',
    icon: UserRound,
    groups: ['People'],
    landing: '/hr/employees',
    sections: [],
  },
  {
    key: 'projects',
    label: 'Projects',
    tabLabel: 'Projects',
    icon: FolderKanban,
    groups: [
      'Project delivery', 'Project planning', 'Project finance',
      'Project resources', 'Project governance', 'Project configuration',
      'Project collaboration', 'Project intelligence',
    ],
    landing: '/projects/projects',
    sections: [],
  },
  { key: 'ai_calling', label: 'AI Calling', tabLabel: 'AI Calling', icon: Bot, groups: ['AI Calling'], landing: '/ai-calling', sections: [] },
  { key: 'support', label: 'Support', tabLabel: 'Support', icon: LifeBuoy, groups: ['Operations'], landing: '/support', sections: [] },
  { key: 'growth', label: 'Growth & marketing', tabLabel: 'Growth', icon: Megaphone, groups: ['Growth'], landing: '/marketing/campaigns', sections: [] },
  { key: 'workspace', label: 'Workspace & settings', tabLabel: 'Workspace', icon: Settings, groups: ['Workspace'], landing: '/settings', sections: [] },
]

export const PRIMARY_DOMAIN_KEYS = ['overview', 'crm', 'sell', 'inventory', 'buy', 'finance', 'people', 'projects']

export const NAV_DOMAINS = DOMAIN_DEFINITIONS.map((domain) => ({
  ...domain,
  tabLabel: domain.tabLabel ?? domain.label,
}))

const MENU_TO_DOMAIN = {
  dashboard: 'overview',
  assistant: 'overview',
  crm: 'crm',
  sales: 'sell',
  pos: 'sell',
  inventory: 'inventory',
  warehouse: 'inventory',
  procurement: 'buy',
  finance: 'finance',
  hr: 'people',
  projects: 'projects',
  ai_calling: 'ai_calling',
  support: 'support',
  marketing: 'growth',
  settings: 'workspace',
}

export function domainForPath(path = '') {
  const descriptor = describePath(path)
  const key = MENU_TO_DOMAIN[descriptor?.menu ?? menuForPath(path)]
  return key ?? 'overview'
}

export function domainByKey(key) {
  return NAV_DOMAINS.find((domain) => domain.key === key) ?? NAV_DOMAINS[0]
}

export function buildDomainSections(domain, auth) {
  const groups = NAV_GROUPS.filter((group) => domain.groups.includes(group.label))
  const allItems = groups.flatMap((group) => group.items)
  const sections = []
  const used = new Set()

  const push = (label, items) => {
    const visible = items.filter((item) => canNavigate(item, auth))
    if (visible.length) sections.push({ key: `${domain.key}:${label}`, label, items: visible })
  }

  for (const section of domain.sections ?? []) {
    const paths = new Set(section.paths)
    const items = allItems.filter((item) => paths.has(item.to) && !used.has(item.to))
    items.forEach((item) => used.add(item.to))
    push(section.label, items)
  }

  for (const group of groups) {
    const remaining = group.items.filter((item) => !used.has(item.to))
    remaining.forEach((item) => used.add(item.to))
    push((domain.sections?.length || groups.length > 1) ? group.label : '', remaining)
  }
  return sections
}

export function filterNavDomains(auth) {
  return NAV_DOMAINS.map((domain) => {
    const sections = buildDomainSections(domain, auth)
    return {
      ...domain,
      sections,
      count: sections.reduce((total, section) => total + section.items.length, 0),
    }
  }).filter((domain) => domain.count > 0)
}

export function domainLandingPath(domain, auth) {
  const paths = buildDomainSections(domain, auth).flatMap((section) => section.items.map((item) => item.to))
  if (domain.landing && paths.includes(domain.landing)) return domain.landing
  return paths[0] ?? null
}

export function allNavItems() {
  return NAV_GROUPS.flatMap((group) => group.items.map((item) => ({ ...item, group: group.label })))
}
