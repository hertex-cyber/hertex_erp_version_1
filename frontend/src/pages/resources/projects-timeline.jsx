import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  CalendarRange,
  Clock3,
  Flag,
  FolderKanban,
  ListChecks,
  RefreshCw,
} from 'lucide-react'
import { api, apiErrorMessage } from '../../lib/api'
import { dateLabel, titleCase } from '../../lib/format'
import { EmptyState, PageHeader, SectionCard, Spinner } from '../../components/ui'

const EVENT_STYLES = {
  task: { icon: ListChecks, dot: 'bg-primary/15 text-primary', label: 'Task' },
  time: { icon: Clock3, dot: 'bg-emerald-50 text-emerald-700', label: 'Time' },
  milestone: { icon: Flag, dot: 'bg-gold-soft text-gold', label: 'Milestone' },
}

const STATUS_TONES = {
  backlog: 'bg-surface-2 text-muted',
  todo: 'bg-surface-2 text-ink-soft',
  in_progress: 'bg-primary-soft text-primary',
  blocked: 'bg-rose-50 text-rose-700',
  in_review: 'bg-amber-50 text-amber-700',
  done: 'bg-emerald-50 text-emerald-700',
  accepted: 'bg-emerald-50 text-emerald-700',
  closed: 'bg-surface-2 text-muted',
}

const badgeClass = (status) => STATUS_TONES[status] ?? 'bg-surface-2 text-ink-soft'

function SummaryCard({ label, value, hint, icon: Icon }) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-muted">{label}</p>
        <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-primary-soft text-primary">
          <Icon size={15} />
        </span>
      </div>
      <p className="mt-3 text-2xl font-bold tabular-nums text-ink">{value}</p>
      <p className="mt-1 text-[11px] text-muted">{hint}</p>
    </div>
  )
}

export function MyTimelinePage() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const load = () => {
    setLoading(true)
    setError(null)
    api.get('/projects/my-timeline')
      .then((response) => setData(response.data))
      .catch((requestError) => setError(apiErrorMessage(requestError, 'Could not load your timeline.')))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [])

  const events = useMemo(() => {
    if (!data) return []
    const taskEvents = (data.tasks ?? [])
      .filter((task) => task.due_date || task.start_date)
      .map((task) => ({
        key: `task-${task.id}`,
        kind: 'task',
        date: task.due_date || task.start_date,
        title: task.title,
        subtitle: `${task.project_name || 'Project'} · ${task.number || 'Task'}`,
        meta: titleCase(task.status),
        projectId: task.project_id,
      }))
    const timeEvents = (data.time_entries ?? []).map((entry) => ({
      key: `time-${entry.id}`,
      kind: 'time',
      date: entry.entry_date,
      title: `Logged ${entry.hours}h · ${entry.work_item_title || 'Work item'}`,
      subtitle: entry.project_name || 'Project',
      meta: titleCase(entry.status),
      projectId: entry.project_id,
    }))
    const milestoneEvents = (data.milestones ?? [])
      .filter((milestone) => milestone.due_date)
      .map((milestone) => ({
        key: `milestone-${milestone.id}`,
        kind: 'milestone',
        date: milestone.due_date,
        title: milestone.name,
        subtitle: milestone.project_name || 'Project',
        meta: titleCase(milestone.status),
        projectId: milestone.project_id,
      }))
    return [...taskEvents, ...timeEvents, ...milestoneEvents]
      .filter((event) => event.date)
      .sort((left, right) => String(left.date).localeCompare(String(right.date)))
  }, [data])

  if (loading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Spinner className="h-6 w-6" />
      </div>
    )
  }

  if (error) {
    return (
      <EmptyState
        title="Timeline unavailable"
        description={error}
        action={<button type="button" className="btn-primary" onClick={load}>Try again</button>}
      />
    )
  }

  const projects = data?.projects ?? []
  const tasks = data?.tasks ?? []
  const timesheets = data?.timesheets ?? []
  const summary = data?.summary ?? {}

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Projects"
        title="My timeline"
        description="Your assigned projects, tasks, milestones and logged time in one employee-specific view."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Link to="/projects/time-entries" className="btn-secondary">Log time</Link>
            <Link to="/projects/projects" className="btn-secondary">My projects</Link>
            <button type="button" className="btn-secondary" onClick={load}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        }
      />

      {!data?.employee ? (
        <EmptyState
          title="No employee profile linked"
          description="Link this login to an employee record to see a personal project timeline."
        />
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <SummaryCard label="Projects" value={summary.projects ?? projects.length} hint="Projects you manage or have work in" icon={FolderKanban} />
            <SummaryCard label="Open tasks" value={summary.open_tasks ?? 0} hint={`${summary.tasks ?? tasks.length} assigned or managed tasks`} icon={ListChecks} />
            <SummaryCard label="Logged hours" value={summary.logged_hours ?? 0} hint="Your recorded time entries" icon={Clock3} />
            <SummaryCard label="Timesheets" value={summary.timesheets ?? timesheets.length} hint="Your recent weekly timesheets" icon={CalendarRange} />
          </div>

          <div className="grid gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(320px,0.65fr)]">
            <SectionCard
              title="Timeline"
              description="Dated milestones, task dates and logged time across your project work."
            >
              {events.length ? (
                <div className="relative ml-3 space-y-5 border-l border-line py-5 pl-6">
                  {events.map((event) => {
                    const style = EVENT_STYLES[event.kind]
                    const Icon = style.icon
                    return (
                      <div key={event.key} className="relative">
                        <span className={`absolute -left-[38px] top-0.5 inline-flex h-6 w-6 items-center justify-center rounded-full ring-4 ring-surface ${style.dot}`}>
                          <Icon size={12} />
                        </span>
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0">
                            {event.projectId ? (
                              <Link to={`/projects/projects/${event.projectId}`} className="text-sm font-bold text-ink hover:text-primary hover:underline">
                                {event.title}
                              </Link>
                            ) : (
                              <p className="text-sm font-bold text-ink">{event.title}</p>
                            )}
                            <p className="mt-1 text-[11px] text-muted">{event.subtitle}</p>
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[10px] font-semibold text-muted">{dateLabel(event.date)}</span>
                            <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[10px] font-semibold text-ink-soft">{event.meta}</span>
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="p-5">
                  <EmptyState compact title="No timeline events yet" description="Tasks with dates, project milestones and logged time will appear here." />
                </div>
              )}
            </SectionCard>

            <div className="space-y-6">
              <SectionCard title="My projects" description="Projects where you are manager or have assigned work.">
                {projects.length ? (
                  <div className="divide-y divide-line">
                    {projects.map((project) => (
                      <Link key={project.id} to={`/projects/projects/${project.id}`} className="block px-5 py-3.5 transition hover:bg-surface-2/60">
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-bold text-ink">{project.name}</p>
                            <p className="mt-1 text-[11px] text-muted">
                              {project.code || project.number} · {titleCase(project.role)}
                            </p>
                          </div>
                          <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${badgeClass(project.status)}`}>{titleCase(project.status)}</span>
                        </div>
                        {(project.start_date || project.end_date) && (
                          <p className="mt-2 text-[10px] text-muted">
                            {project.start_date ? dateLabel(project.start_date) : '—'} → {project.end_date ? dateLabel(project.end_date) : '—'}
                          </p>
                        )}
                      </Link>
                    ))}
                  </div>
                ) : (
                  <div className="p-4"><EmptyState compact title="No projects yet" description="Project assignments will appear here." /></div>
                )}
              </SectionCard>

              <SectionCard title="Assigned tasks" description="Work items assigned to you or in projects you manage.">
                {tasks.length ? (
                  <div className="divide-y divide-line">
                    {tasks.slice(0, 12).map((task) => (
                      <Link key={task.id} to={`/projects/projects/${task.project_id}`} className="block px-5 py-3 transition hover:bg-surface-2/60">
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-xs font-bold text-ink">{task.title}</p>
                            <p className="mt-1 text-[10px] text-muted">{task.project_name || 'Project'} · {task.number || 'Task'}</p>
                          </div>
                          <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${badgeClass(task.status)}`}>{titleCase(task.status)}</span>
                        </div>
                        {task.due_date && <p className="mt-1.5 text-[10px] text-muted">Due {dateLabel(task.due_date)}</p>}
                      </Link>
                    ))}
                    {tasks.length > 12 && (
                      <div className="px-5 py-3 text-[11px] text-muted">
                        <Link to="/projects/work-items" className="font-semibold text-primary hover:underline">View all {tasks.length} tasks</Link>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="p-4"><EmptyState compact title="No tasks yet" description="Assigned work items will appear here." /></div>
                )}
              </SectionCard>

              {timesheets.length > 0 && (
                <SectionCard title="Recent timesheets" description="Your weekly time submissions.">
                  <div className="divide-y divide-line">
                    {timesheets.slice(0, 5).map((sheet) => (
                      <div key={sheet.id} className="flex items-center justify-between gap-3 px-5 py-3">
                        <div>
                          <p className="text-xs font-bold text-ink">Week of {dateLabel(sheet.week_start)}</p>
                          <p className="mt-0.5 text-[10px] text-muted">{sheet.total_hours}h total · {sheet.billable_hours}h billable</p>
                        </div>
                        <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${badgeClass(sheet.status)}`}>{titleCase(sheet.status)}</span>
                      </div>
                    ))}
                  </div>
                </SectionCard>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
