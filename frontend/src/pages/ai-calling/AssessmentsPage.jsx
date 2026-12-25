import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ClipboardList } from 'lucide-react'
import { Badge, Modal, SectionCard } from '../../components/ui'
import { api, apiErrorMessage } from '../../lib/api'
import { formatDateTime } from '../../lib/aiCalling'
import { CallingPageHeader, DataTable, InlineEmpty, Notice, RequestError } from './shared'

const OUTCOMES = ['qualified', 'interested', 'callback_requested', 'not_interested', 'no_answer', 'wrong_number', 'opted_out', 'needs_human', 'unknown']

export default function AssessmentsPage() {
  const [assessments, setAssessments] = useState([])
  const [filters, setFilters] = useState({ status: '', outcome: '' })
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState('')
  const [detail, setDetail] = useState(null)
  const [review, setReview] = useState(null)
  const [reviewForm, setReviewForm] = useState({ decision: 'approved', notes: '' })
  const [reviewError, setReviewError] = useState('')

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const params = { limit: 500 }
      if (filters.status) params.status = filters.status
      if (filters.outcome) params.outcome = filters.outcome
      const response = await api.get('/ai-calling/assessments', { params })
      setAssessments(response.data)
      setError('')
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [filters])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const stats = useMemo(() => assessments.reduce((accumulator, item) => {
    accumulator.total += 1
    if (item.requires_human_review && !item.review_decision) accumulator.pending_review += 1
    if (item.low_confidence) accumulator.low_confidence += 1
    if (item.review_decision) accumulator.reviewed += 1
    return accumulator
  }, { total: 0, pending_review: 0, low_confidence: 0, reviewed: 0 }), [assessments])

  const openReview = (item, decision) => {
    setReview(item)
    setReviewForm({ decision, notes: '' })
    setReviewError('')
  }

  const submitReview = async (event) => {
    event.preventDefault()
    if (reviewForm.decision === 'rejected' && reviewForm.notes.trim().length < 3) {
      setReviewError('Rejection requires notes (minimum 3 characters).')
      return
    }
    setBusyId(review.call_id)
    setReviewError('')
    try {
      await api.post(`/ai-calling/calls/${review.call_id}/assessment/review`, {
        decision: reviewForm.decision,
        notes: reviewForm.notes.trim(),
      })
      setNotice(`Assessment for call ${review.call_id.slice(0, 8)} ${reviewForm.decision}.`)
      setReview(null)
      await refresh()
      if (detail?.call_id === review.call_id) {
        const detailResponse = await api.get(`/ai-calling/calls/${review.call_id}/assessment`)
        setDetail(detailResponse.data)
      }
    } catch (requestError) {
      setReviewError(apiErrorMessage(requestError))
    } finally {
      setBusyId('')
    }
  }

  return (
    <div>
      <CallingPageHeader
        title="Call assessments"
        description="Review evidence-backed outcomes, confidence thresholds, and human approval decisions."
        onRefresh={refresh}
        refreshing={refreshing}
      />
      <Notice tone="info">Assessments guide CRM automation and follow-up. Low-confidence or mandatory-review results stay pending until a reviewer approves or rejects them.</Notice>
      <Notice tone="positive">{notice}</Notice>
      <RequestError>{error}</RequestError>

      <div className="mb-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Assessments shown</p><p className="mt-1 text-xl font-bold text-ink">{stats.total}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Needs human review</p><p className="mt-1 text-xl font-bold text-amber-700">{stats.pending_review}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Low confidence</p><p className="mt-1 text-xl font-bold text-rose-700">{stats.low_confidence}</p></div>
        <div className="card p-4"><p className="text-[10px] font-bold uppercase tracking-wider text-muted">Reviewed</p><p className="mt-1 text-xl font-bold text-emerald-700">{stats.reviewed}</p></div>
      </div>

      <SectionCard
        title="Assessment queue"
        description="Filter by review status or call outcome."
        action={(
          <div className="flex flex-wrap gap-2">
            <select className="input w-36" aria-label="Filter assessments by status" value={filters.status} onChange={(event) => setFilters((current) => ({ ...current, status: event.target.value }))}>
              <option value="">All statuses</option>
              {['pending_review', 'approved', 'rejected', 'completed', 'failed'].map((status) => <option key={status} value={status}>{status}</option>)}
            </select>
            <select className="input w-44" aria-label="Filter assessments by outcome" value={filters.outcome} onChange={(event) => setFilters((current) => ({ ...current, outcome: event.target.value }))}>
              <option value="">All outcomes</option>
              {OUTCOMES.map((outcome) => <option key={outcome} value={outcome}>{outcome}</option>)}
            </select>
          </div>
        )}
      >
        {loading ? <p className="p-5 text-sm text-muted">Loading assessments…</p> : !assessments.length ? (
          <InlineEmpty icon={ClipboardList} title="No assessments found" description="Assessments appear after transcript analysis or API ingestion." />
        ) : (
          <DataTable columns={['Call / outcome', 'Status', 'Score / confidence', 'Recommendation', 'Review', 'Actions']}>
            {assessments.map((item) => (
              <tr key={item.id}>
                <td className="px-5 py-3">
                  <Link to={`/ai-calling/calls/${item.call_id}`} className="font-mono text-xs font-semibold text-primary hover:underline">{item.call_id.slice(0, 8)}</Link>
                  <p className="mt-0.5 text-xs text-muted">{item.outcome || 'unknown outcome'}</p>
                </td>
                <td className="px-5 py-3">
                  <Badge tone={item.status === 'approved' ? 'positive' : item.status === 'rejected' ? 'danger' : item.requires_human_review ? 'warning' : 'info'}>{item.status}</Badge>
                  {item.requires_human_review && !item.review_decision && <p className="mt-1 text-[11px] text-amber-700">review required</p>}
                </td>
                <td className="px-5 py-3 text-xs text-muted">
                  <p className="font-semibold text-ink">{item.qualification_score ?? '—'} / 100</p>
                  <p>confidence {Math.round((item.confidence || 0) * 100)}% · threshold {Math.round((item.confidence_threshold || 0) * 100)}%</p>
                </td>
                <td className="px-5 py-3 text-xs text-ink-soft">{item.recommended_next_action || '—'}</td>
                <td className="px-5 py-3 text-xs text-muted">
                  {item.review_decision ? <><Badge tone={item.review_decision === 'approved' ? 'positive' : 'danger'}>{item.review_decision}</Badge><p className="mt-1">{formatDateTime(item.reviewed_at)}</p></> : 'Pending'}
                </td>
                <td className="px-5 py-3">
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className="btn-secondary" onClick={() => setDetail(item)}>Details</button>
                    {!item.review_decision && (
                      <>
                        <button type="button" className="btn-secondary" disabled={busyId === item.call_id} onClick={() => openReview(item, 'approved')}>Approve</button>
                        <button type="button" className="btn-secondary text-rose-600" disabled={busyId === item.call_id} onClick={() => openReview(item, 'rejected')}>Reject</button>
                      </>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </SectionCard>

      <Modal
        open={Boolean(detail)}
        onClose={() => setDetail(null)}
        title="Assessment details"
        description={detail ? `Call ${detail.call_id}` : ''}
        size="lg"
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setDetail(null)}>Close</button>
            {detail && <Link to={`/ai-calling/calls/${detail.call_id}`} className="btn-primary">Open call record</Link>}
          </>
        )}
      >
        {detail && (
          <div className="space-y-4 text-sm">
            <div className="flex flex-wrap gap-2">
              <Badge>{detail.outcome || 'unknown'}</Badge>
              <Badge>score {detail.qualification_score ?? '—'}</Badge>
              <Badge>confidence {Math.round((detail.confidence || 0) * 100)}%</Badge>
              {detail.low_confidence && <Badge tone="warning">low confidence</Badge>}
            </div>
            {detail.summary && <p className="leading-relaxed text-ink-soft">{detail.summary}</p>}
            <div className="grid gap-3 sm:grid-cols-3">
              <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Signals</p><pre className="max-h-40 overflow-auto rounded-xl bg-surface-2 p-2 text-[11px]">{JSON.stringify(detail.signals || [], null, 2)}</pre></div>
              <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Requirements</p><pre className="max-h-40 overflow-auto rounded-xl bg-surface-2 p-2 text-[11px]">{JSON.stringify(detail.requirements || [], null, 2)}</pre></div>
              <div><p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-muted">Objections</p><pre className="max-h-40 overflow-auto rounded-xl bg-surface-2 p-2 text-[11px]">{JSON.stringify(detail.objections || [], null, 2)}</pre></div>
            </div>
            {detail.review_decision && (
              <div className="rounded-xl bg-surface-2 p-3 text-xs">
                <p className="font-semibold text-ink">Review: {detail.review_decision}</p>
                {detail.review_notes && <p className="mt-1 text-muted">{detail.review_notes}</p>}
              </div>
            )}
          </div>
        )}
      </Modal>

      <Modal
        open={Boolean(review)}
        onClose={() => setReview(null)}
        title={reviewForm.decision === 'approved' ? 'Approve assessment' : 'Reject assessment'}
        description="This decision is recorded against the assessment and audit trail."
        footer={(
          <>
            <button type="button" className="btn-secondary" onClick={() => setReview(null)}>Cancel</button>
            <button type="submit" form="assessment-list-review-form" className="btn-primary" disabled={busyId === review?.call_id}>{busyId === review?.call_id ? 'Saving…' : `Confirm ${reviewForm.decision}`}</button>
          </>
        )}
      >
        <form id="assessment-list-review-form" className="space-y-3" onSubmit={submitReview}>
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
