import { useEffect, useMemo, useState } from 'react'
import { FileSpreadsheet, Upload } from 'lucide-react'
import { apiErrorMessage } from '../lib/api'
import { parseCsvObjects } from '../lib/csv'
import { toast } from '../store/toast'
import { Badge, Modal, Spinner } from './ui'

const STATUS_TONES = { valid: 'positive', duplicate: 'warning', invalid: 'danger' }

function defaultRowSummary(row) {
  const normalized = row.normalized || {}
  const name = normalized.name || [normalized.first_name, normalized.last_name].filter(Boolean).join(' ')
  return [name, normalized.email, normalized.phone].filter(Boolean).join(' · ') || '—'
}

export default function CsvImportModal({
  open,
  onClose,
  title,
  description,
  columnsHelp,
  sampleCsv,
  previewRequest,
  commitRequest,
  onImported,
  successMessage,
  rowSummary = defaultRowSummary,
}) {
  const [text, setText] = useState('')
  const [filename, setFilename] = useState('')
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  useEffect(() => {
    if (!open) return
    setText('')
    setFilename('')
    setPreview(null)
    setError('')
    setBusy('')
  }, [open])

  const parsed = useMemo(() => parseCsvObjects(text), [text])

  const updateText = (value) => {
    setText(value)
    setPreview(null)
    setError('')
  }

  const loadFile = async (event) => {
    const file = event.target.files?.[0]
    if (!file) return
    setFilename(file.name)
    updateText(await file.text())
    event.target.value = ''
  }

  const runPreview = async () => {
    if (!parsed.rows.length) return
    setBusy('preview')
    setError('')
    try {
      const data = await previewRequest(parsed.rows, filename)
      setPreview(data)
    } catch (requestError) {
      setPreview(null)
      setError(apiErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  const runImport = async () => {
    if (!preview || !parsed.rows.length) return
    setBusy('commit')
    setError('')
    try {
      const result = await commitRequest(parsed.rows, filename, preview)
      toast.success(
        'Import complete',
        successMessage ? successMessage(result) : 'The records were imported.',
      )
      onImported?.(result)
      onClose?.()
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  const rows = preview?.rows ?? []
  const importable = preview?.valid_count ?? 0

  return (
    <Modal
      open={open}
      onClose={() => !busy && onClose?.()}
      title={title}
      description={description}
      size="lg"
      footer={
        <>
          <button type="button" className="btn-secondary" onClick={onClose} disabled={Boolean(busy)}>
            Close
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={runPreview}
            disabled={Boolean(busy) || !parsed.rows.length}
          >
            {busy === 'preview' ? <Spinner className="h-4 w-4" /> : <FileSpreadsheet size={15} />}
            Preview
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={runImport}
            disabled={Boolean(busy) || !preview || importable === 0}
          >
            {busy === 'commit' ? <Spinner className="h-4 w-4" /> : <Upload size={15} />}
            Import {importable} record{importable === 1 ? '' : 's'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-xs leading-relaxed text-muted">{columnsHelp}</p>
        <div className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
          <label className="block text-xs font-semibold text-ink-soft">
            CSV file
            <input
              className="input mt-1"
              type="file"
              accept=".csv,text/csv,text/plain"
              onChange={(event) => void loadFile(event)}
            />
          </label>
          {sampleCsv && (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setFilename('sample.csv')
                updateText(sampleCsv)
              }}
            >
              Load sample
            </button>
          )}
        </div>
        <label className="block text-xs font-semibold text-ink-soft">
          CSV content
          <textarea
            className="input mt-1 min-h-36 font-mono text-xs"
            placeholder={sampleCsv}
            value={text}
            onChange={(event) => updateText(event.target.value)}
          />
        </label>
        {parsed.error && text.trim() && <p className="text-xs font-semibold text-amber-700">{parsed.error}</p>}
        {!parsed.error && (
          <p className="text-xs text-muted">
            Parsed {parsed.rows.length} row{parsed.rows.length === 1 ? '' : 's'} from {parsed.headers.length} column{parsed.headers.length === 1 ? '' : 's'}.
          </p>
        )}
        {preview && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {[
                ['Rows', preview.row_count],
                ['Valid', preview.valid_count],
                ['Duplicates', preview.duplicate_count],
                ['Invalid', preview.invalid_count],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl border border-line p-3">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-muted">{label}</p>
                  <p className="display mt-1 text-xl font-semibold text-ink">{value ?? 0}</p>
                </div>
              ))}
            </div>
            <div className="max-h-64 overflow-auto rounded-xl border border-line">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-surface-2 text-[10px] uppercase tracking-wider text-muted">
                  <tr>
                    <th className="px-3 py-2">Row</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Record</th>
                    <th className="px-3 py-2">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.row_number} className="border-t border-line align-top">
                      <td className="px-3 py-2 tabular-nums text-muted">{row.row_number}</td>
                      <td className="px-3 py-2">
                        <Badge tone={STATUS_TONES[row.status]}>{row.status}</Badge>
                      </td>
                      <td className="px-3 py-2 font-medium text-ink">{rowSummary(row)}</td>
                      <td className="px-3 py-2 text-muted">
                        {row.errors?.length ? (
                          <span className="text-rose-700">{row.errors.join('; ')}</span>
                        ) : row.duplicate_reason ? (
                          row.duplicate_contact_id || row.duplicate_lead_id
                            ? `Matches existing ${row.duplicate_entity || 'record'} (${row.duplicate_reason})`
                            : row.duplicate_reason
                        ) : (
                          'Ready to import'
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {error && <p role="alert" className="rounded-xl bg-rose-50 p-3 text-xs font-semibold text-rose-700">{error}</p>}
      </div>
    </Modal>
  )
}
