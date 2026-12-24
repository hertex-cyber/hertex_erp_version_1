import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, RefreshCw, RotateCcw, XCircle } from 'lucide-react'
import { Badge, LoadingBlock, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime, formatDuration } from '../../lib/aiCalling'
import { CallingPageHeader, Notice, RequestError } from './shared'

function callTone(call) {
  if (!call) return 'neutral'
  if (call.error_code || call.status === 'failed') return 'danger'
  if (call.status === 'completed') return 'positive'
  if (['queued', 'scheduled', 'ringing', 'in_progress'].includes(call.status)) return 'info'
  return 'neutral'
}

const cancellableStatuses = new Set(['queued', 'scheduled', 'dispatching', 'ringing', 'in_progress'])
const retryableStatuses = new Set(['failed', 'busy', 'no_answer', 'cancelled', 'expired'])

export default function CallDetailPage() {
  const { callId } = useParams()
  const navigate = useNavigate()
  const [call, setCall] = useState(null)
  const [job, setJob] = useState(null)
  const [events, setEvents] = useState([])
  const [transcript, setTranscript] = useState(null)
  const [assessment, setAssessment] = useState(null)
  const [sectionErrors, setSectionErrors] = useState({})
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyKey, setBusyKey] = useState('')
  const [reviewOpen, setReviewOpen] = useState(false)
  const [reviewForm, setReviewForm] = useState({ decision: 'approved', notes: '' })
  const [reviewError, setReviewError] = useState('')

  const load = useCallback(async () => {
    setRefreshing(true)
    const [callResult, jobResult, eventsResult, transcriptResult, assessmentResult] = await Promise.allSettled([
      api.get(`/ai-calling/calls/${callId}`),
      api.get(`/ai-calling/calls/${callId}/job`),
      api.get(`/ai-calling/calls/${callId}/events`),
      api.get(`/ai-calling/calls/${callId}/transcript`),
      api.get(`/ai-calling/calls/${callId}/assessment`),
    ])
    const nextErrors = {}
    if (callResult.status === 'fulfilled') setCall(callResult.value.data)
    else nextErrors.call = apiErrorMessage(callResult.reason)
    if (jobResult.status === 'fulfilled') setJob(jobResult.value.data)
    else { setJob(null); nextErrors.job = apiErrorMessage(jobResult.reason) }
    if (eventsResult.status === 'fulfilled') setEvents(eventsResult.value.data)
    else { setEvents([]); nextErrors.events = apiErrorMessage(eventsResult.reason) }
    if (transcriptResult.status === 'fulfilled') setTranscript(transcriptResult.value.data)
    else { setTranscript(null); nextErrors.transcript = apiErrorMessage(transcriptResult.reason) }
    if (assessmentResult.status === 'fulfilled') setAssessment(assessmentResult.value.data)
    else { setAssessment(null); nextErrors.assessment = apiErrorMessage(assessmentResult.reason) }
    setSectionErrors(nextErrors)
    setError(nextErrors.call || '')
    setLoading(false)
    setRefreshing(false)
  }, [callId])

  useEffect(() => {
    void load()
  }, [load])

  const durationFromEvents = useMemo(() => {
    if (!call) return 0
    if (call.duration_seconds) return call.duration_seconds
    if (call.started_at && call.ended_at) return Math.max(0, Math.round((new Date(call.ended_at) - new Date(call.started_at)) / 1000))
    return 0
  }, [call])

  const cancelCall = async () => {
    const reason = window.prompt('Reason for cancelling this call (minimum 3 characters):', 'cancelled_by_user')?.trim() || ''
    if (reason.length < 3) return
    setBusyKey('cancel')
    setError('')
    setNotice('')
    try {
      await api.post(`/ai-calling/calls/${callId}/cancel`, { reason })
      setNotice('Call cancellation requested.')
      await load()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  const retryCall = async () => {
    if (!window.confirm(`Create a retry call to ${call.to_number}?`)) return
    setBusyKey('retry')
    setError('')
    setNotice('')
    try {
      const response = await api.post(`/ai-calling/calls/${callId}/retry`, {})
      navigate(`/ai-calling/calls/${response.data.id}`)
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
      setBusyKey('')
    }
  }

  const openReview = (decision) => {
    setReviewForm({ decision, notes: '' })
    setReviewError('')
    setReviewOpen(true)
  }

  const submitReview = async (event) => {
    event.preventDefault()
    setReviewError('')
    if (reviewForm.decision === 'rejected' && reviewForm.notes.trim().length < 3) {
      setReviewError('Rejection requires review notes (minimum 3 characters).')
      return
    }
    setBusyKey('review')
    try {
      const response = await api.post(`/ai-calling/calls/${callId}/assessment/review`, {
        decision: reviewForm.decision,
        notes: reviewForm.notes.trim(),
      })
      setAssessment(response.data)
      setReviewOpen(false)
      setNotice(`Assessment ${reviewForm.decision}.`)
    } catch (requestError) {
      setReviewError(apiErrorMessage(requestError))
    } finally {
      setBusyKey('')
    }
  }

  if (loading) return <LoadingBlock label="Loading call record…" />
  if (!call) return <RequestError>{error || 'Call not found.'}</RequestError>

  return (
    <div>
      <CallingPageHeader
        title={`Call to ${call.to_number}`}
        description={`${call.direction} call · ${call.provider} · agent version ${call.agent_version_number}`}
        onRefresh={load}
        refreshing={refreshing}
        actions={(
          <>
            <button type="button" className="btn-secondary" onClick={() => navigate('/ai-calling/calls')}><ArrowLeft size={15} /> Back to calls</button>
            {cancellableStatuses.has(call.status) && <button type="button" className="btn-secondary text-rose-600" disabled={busyKey === 'cancel'} onClick={() => void cancelCall()}><XCircle size={15} /> {busyKey === 'cancel' ? 'Cancelling…' : 'Cancel call'}</button>}
            {retryableStatuses.has(call.status) && <button type="button" className="btn-secondary" disabled={busyKey === 'retry'} onClick={() => void retryCall()}><RotateCcw size={15} /> {busyKey === 'retry' ? 'Retrying…' : 'Retry call'}</button>}
          </>
        )}
      />
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Badge tone={callTone(call)}>{call.status}</Badge>
        <span className="text-xs text-muted">Attempt {call.attempt_number} · Duration {formatDuration(durationFromEvents)}</span>
        {call.provider_call_id && <span className="font-mono text-[11px] text-muted">Provider call {call.provider_call_id}</span>}
        {call.retry_of_call_id && <Link to={`/ai-calling/calls/${call.retry_of_call_id}`} className="text-xs text-primary underline">Retry of {call.retry_of_call_id.slice(0, 8)}</Link>}
      </div>
      {call.error_message && <Notice tone="danger">{call.error_code ? `${call.error_code}: ` : ''}{call.error_message}</Notice>}

      <div className="mb-5 grid gap-5 xl:grid-cols-3">
        <SectionCard title="Call details" description="Timestamps and routing identifiers." bodyClassName="space-y-2 p-5 text-xs">
          <div className="flex justify-between gap-3"><span className="text-muted">Agent</span><Link to={`/ai-calling/agents/${call.agent_id}`} className="font-semibold text-primary hover:underline">Open agent</Link></div>
          <div className="flex justify-between gap-3"><span className="text-muted">From</span><span className="font-mono text-ink">{call.from_number || 'default'}</span></div>
          <div className="flex justify-between gap-3"><span className="text-muted">Scheduled</span><span className="text-ink">{call.scheduled_at ? formatDateTime(call.scheduled_at) : 'Immediate'}</span></div>
          <div className="flex justify-between gap-3"><span className="text-muted">Started</span><span className="text-ink">{call.started_at ? formatDateTime(call.started_at) : '—'}</span></div>
          <div className="flex justify-between gap-3"><span className="text-muted">Answered</span><span className="text-ink">{call.answered_at ? formatDateTime(call.answered_at) : '—'}</span></div>
          <div className="flex justify-between gap-3"><span className="text-muted">Ended</span><span className="text-ink">{call.ended_at ? formatDateTime(call.ended_at) : '—'}</span></div>
          <div className="flex justify-between gap-3"><span className="text-muted">Created</span><span className="text-ink">{formatDateTime(call.created_at)}</span></div>
        </SectionCard>

        <SectionCard title="Worker job" description="Queue and lease details for dispatch." bodyClassName="p-5">
          {job ? (
            <div className="space-y-2 text-xs">
              <div className="flex flex-wrap items-center gap-2"><Badge tone={job.status === 'completed' ? 'positive' : job.status === 'failed' || job.status === 'dead_letter' ? 'danger' : job.status === 'leased' ? 'info' : 'warning'}>{job.status}</Badge><span className="text-muted">{job.job_type} · {job.provider}</span></div>
              <div className="flex justify-between gap-3"><span className="text-muted">Attempts</span><span className="text-ink">{job.attempts} / {job.max_attempts}</span></div>
              <div className="flex justify-between gap-3"><span className="text-muted">Scheduled</span><span className="text-ink">{formatDateTime(job.scheduled_at)}</span></div>
              <div className="flex justify-between gap-3"><span className="text-muted">Lease owner</span><span className="truncate font-mono text-ink">{job.lease_owner || '—'}</span></div>
              <div className="flex justify-between gap-3"><span className="text-muted">Lease expires</span><span className="text-ink">{job.lease_expires_at ? formatDateTime(job.lease_expires_at) : '—'}</span></div>
              {job.last_error && <p className="rounded-lg bg-rose-50 p-2 text-rose-700">{job.last_error}</p>}
            </div>
          ) : <p className="text-sm text-muted">{sectionErrors.job || 'No job record found for this call.'}</p>}
        </SectionCard>

        <SectionCard title="Execution context" description="Mutable metadata supplied at dispatch." bodyClassName="p-5">
          <pre className="max-h-52 overflow-auto rounded-xl bg-surface-2 p-3 text-[11px]">{JSON.stringify(call.context || {}, null, 2)}</pre>
        </SectionCard>
      </div>

      <SectionCard
        title="Event timeline"
        description="State transitions recorded for this call."
        action={<button type="button" className="btn-secondary" onClick={() => void load()}><RefreshCw size={14} /> Refresh</button>}
        bodyClassName="divide-y divide-line"
      >
        {sectionErrors.events && <div className="p-5"><RequestError>{sectionErrors.events}</RequestError></div>}
        {!events.length && !sectionErrors.events && <p className="p-5 text-sm text-muted">No state events recorded yet.</p>}
        {events.map((event) => (
          <div key={event.id} className="flex flex-wrap items-start justify-between gap-3 p-4 text-xs">
            <div>
              <p className="font-semibold text-ink">{event.from_state || 'start'} → {event.to_state} {event.applied ? '' : '(ignored duplicate)'}</p>
              <p className="mt-0.5 text-muted">{event.reason}</p>
              {event.payload && Object.keys(event.payload).length > 0 && <pre className="mt-1 max-w-xl overflow-auto rounded-lg bg-surface-2 p-2 text-[11px]">{JSON.stringify(event.payload, null, 2)}</pre>}
            </div>
            <span className="whitespace-nowrap text-muted">{formatDateTime(event.occurred_at)}</span>
          </div>
        ))}
      </SectionCard>

      <div className="mt-5 grid gap-5 xl:grid-cols-2">
        <SectionCard title="Transcript" description="Timestamped speaker segments." bodyClassName="p-5">
          {sectionErrors.transcript && <p className="mb-3 text-xs text-muted">{sectionErrors.transcript}</p>}
          {!transcript ? <p className="text-sm text-muted">No transcript is available for this call yet.</p> : (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2 text-[11px] text-muted">
                <Badge>{transcript.segment_count} segments</Badge>
                <Badge>{transcript.sources.join(', ') || 'transcript'}</Badge>
                <span>{Math.round((transcript.duration_ms || 0) / 1000)}s speech</span>
              </div>
              <div className="max-h-[32rem] space-y-3 overflow-auto pr-1">
                {transcript.segments.map((segment) => (
                  <div key={segment.id} className={`rounded-xl p-3 text-sm ${segment.speaker === 'agent' ? 'bg-primary-soft/50' : 'bg-surface-2'}`}>
                    <div className="mb-1 flex items-center justify-between gap-2 text-[10px] font-bold uppercase tracking-wider text-muted">
                      <span>{segment.speaker} · {segment.sequence}</span>
                      <span>{(segment.start_ms / 1000).toFixed(1)}s – {(segment.end_ms / 1000).toFixed(1)}s</span>
                    </div>
                    <p className="whitespace-pre-wrap text-ink-soft">{segment.text}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </SectionCard>

        <SectionCard
          title="Assessment"
          description="Evidence-backed outcome and human review."
          bodyClassName="space-y-4 p-5"
        >
          {sectionErrors.assessment && <p className="text-xs text-muted">{sectionErrors.assessment}</p>}
          {!assessment ? <p className="text-sm text-muted">No assessment has been created for this call yet.</p> : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={assessment.status === 'approved' ? 'positive' : assessment.status === 'rejected' ? 'danger' : assessment.low_confidence || assessment.requires_human_review ? 'warning' : 'info'}>{assessment.status}</Badge>
                <Badge>{assessment.outcome || 'unknown outcome'}</Badge>
                <Badge>confidence {Math.round((assessment.confidence || 0) * 100)}%</Badge>
                <Badge>threshold {Math.round((assessment.confidence_threshold || 0) * 100)}%</Badge>
                {assessment.low_confidence && <Badge tone="warning">low confidence</Badge>}
              </div>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div className="rounded-xl bg-surface-2 p-3"><p className="text-muted">Qualification score</p><p className="mt-1 text-lg font-bold text-ink">{assessment.qualification_score ?? '—'}</p></div>
                <div className="rounded-xl bg-surface-2 p-3"><p className="text-muted">Recommended action</p><p className="mt-1 font-semibold text-ink">{assessment.recommended_next_action || '—'}</p></div>
              </div>
              {assessment.summary && <p className="text-sm leading-relaxed text-ink-soft">{assessment.summary}</p>}
              {assessment.callback_at && <p className="text-xs text-muted">Requested callback: {formatDateTime(assessment.callback_at)}</p>}
              {assessment.review_decision && (
                <div className="rounded-xl bg-surface-2 p-3 text-xs">
                  <p className="font-semibold text-ink">Human review: {assessment.review_decision}</p>
                  {assessment.review_notes && <p className="mt-1 text-muted">{assessment.review_notes}</p>}
                  <p className="mt-1 text-muted">{assessment.reviewed_at ? formatDateTime(assessment.reviewed_at) : ''}</p>
                </div>
              )}
              <div className="grid gap-3 sm:grid-cols-3">
                <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Signals ({assessment.signals?.length || 0})</p><pre className="max-h-32 overflow-auto rounded-lg bg-surface-2 p-2 text-[10px]">{JSON.stringify(assessment.signals || [], null, 2)}</pre></div>
                <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Requirements ({assessment.requirements?.length || 0})</p><pre className="max-h-32 overflow-auto rounded-lg bg-surface-2 p-2 text-[10px]">{JSON.stringify(assessment.requirements || [], null, 2)}</pre></div>
                <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Objections ({assessment.objections?.length || 0})</p><pre className="max-h-32 overflow-auto rounded-lg bg-surface-2 p-2 text-[10px]">{JSON.stringify(assessment.objections || [], null, 2)}</pre></div>
              </div>
              {!assessment.review_decision && (
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="btn-primary" onClick={() => openReview('approved')}>Approve assessment</button>
                  <button type="button" className="btn-secondary text-rose-600" onClick={() => openReview('rejected')}>Reject assessment</button>
                </div>
              )}
              {assessment.requires_human_review && !assessment.review_decision && <p className="text-xs text-amber-700">This assessment is flagged for mandatory human review.</p>}
            </>
          )}
        </SectionCard>
      </div>

      <Modal
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        title={reviewForm.decision === 'approved' ? 'Approve assessment' : 'Reject assessment'}
        description="Human review decisions are recorded in the AI Calling audit trail."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setReviewOpen(false)}>Cancel</button>
            <button type="submit" form="assessment-review-form" className="btn-primary" disabled={busyKey === 'review'}>{busyKey === 'review' ? 'Saving…' : `Confirm ${reviewForm.decision}`}</button>
          </>
        )}
      >
        <form id="assessment-review-form" className="space-y-3" onSubmit={submitReview}>
          <label className="block text-xs font-semibold text-ink-soft">
            Review notes {reviewForm.decision === 'rejected' ? '(required)' : '(optional)'}
            <textarea className="input mt-1 min-h-24" value={reviewForm.notes} onChange={(event) => setReviewForm((current) => ({ ...current, notes: event.target.value }))} />
          </label>
          {reviewError && <RequestError>{reviewError}</RequestError>}
        </form>
      </Modal>
    </div>
  )
}
