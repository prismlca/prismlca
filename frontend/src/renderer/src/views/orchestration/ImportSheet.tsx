/**
 * Importing a product list, in three steps: choose the file, confirm how its columns map to product
 * fields, see what the import would change — then import exactly what was shown. The next delivery of the
 * same list starts from the mapping it had last time. A quantity column whose values read two ways
 * ("1.000 g") and do not show which holds the changes back until the person chooses its number format.
 */
import { useState } from 'react'

import Overlay from '../../components/Overlay'
import { SparkleIcon } from '../../components/icons'
import { orch, readBase64, type Inspection, type Mapping, type NumberWhy, type Preview } from './api'
import { categorySpec } from './categorySpec'
import ImportPreview from './ImportPreview'
import MappingTable from './MappingTable'
import { isQuantity, numberOpen, numberSpec } from './numberFormat'

interface Props {
  portfolioId: string
  /** The list this file is the next delivery of; null for a first import. */
  sourceId: string | null
  onClose: () => void
  onImported: () => void
}

// A backend refusal carries its way out in the message already (shared/backendError.ts).
function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

export default function ImportSheet({ portfolioId, sourceId, onClose, onImported }: Props): JSX.Element {
  const [inspection, setInspection] = useState<Inspection | null>(null)
  const [mapping, setMapping] = useState<Mapping | null>(null)
  const [why, setWhy] = useState<Record<string, string>>({})
  const [numberWhy, setNumberWhy] = useState<Record<string, NumberWhy>>({})
  const [label, setLabel] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  // The mapping the shown changes were computed with: the import takes exactly that one.
  const [previewed, setPreviewed] = useState<Mapping | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const step = async <T,>(what: string, fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(what)
    setError(null)
    try {
      return await fn()
    } catch (e) {
      setError(message(e))
      return undefined
    } finally {
      setBusy(null)
    }
  }

  const inspect = async (uploadId: string, sheet: string | null): Promise<void> => {
    const res = await step('Reading the list…', () => orch.inspect(portfolioId, uploadId, sheet, sourceId))
    if (!res) return
    setInspection(res)
    setMapping({ sheet: res.suggestion.sheet, columns: res.suggestion.columns, key: res.suggestion.key })
    setWhy(res.suggestion.why)
    setNumberWhy(res.suggestion.number_why ?? {})
    setPreview(null)
  }

  const onFile = async (file: File | undefined): Promise<void> => {
    if (!file) return
    setLabel((cur) => cur || file.name.replace(/\.[^.]+$/, ''))
    const uploaded = await step('Uploading…', async () =>
      orch.upload(portfolioId, file.name, await readBase64(file))
    )
    if (uploaded) await inspect(uploaded.upload_id, null)
  }

  const suggest = async (): Promise<void> => {
    if (!inspection || !mapping) return
    const advice = await step('Asking the model…', () =>
      window.prism.orchestration.suggestMapping(
        portfolioId,
        inspection.columns.map((c) => ({ key: c.key, examples: c.examples }))
      )
    )
    if (!advice) return
    if (advice.error) {
      setError(advice.error)
      return
    }
    // The model sees five values of a column and says nothing about its path order or number format: a
    // column that is a category already keeps the order it has, a new one takes the order read from all its
    // values; a number format chosen stays, else a quantity takes the one its values show.
    setMapping((cur) => {
      if (!cur) return cur
      const advised = Object.entries(advice.columns).map(([label, spec]) => {
        const had = cur.columns[label]
        const column = inspection.columns.find((c) => c.key === label)
        if (spec.field !== 'category')
          return [
            label,
            isQuantity(spec.field)
              ? { ...spec, ...numberSpec(column, had, numberWhy[label]) }
              : { ...spec, ...numberSpec(undefined, had, undefined) }
          ]
        const level = spec.level ?? 1
        return [
          label,
          had?.field === 'category'
            ? { ...had, level }
            : { ...categorySpec(column, level), ...numberSpec(undefined, had, undefined) }
        ]
      })
      return {
        ...cur,
        columns: { ...cur.columns, ...Object.fromEntries(advised) },
        key: advice.key.length ? advice.key : cur.key
      }
    })
    setWhy((cur) => ({ ...cur, ...Object.fromEntries(Object.keys(advice.columns).map((k) => [k, 'model'])) }))
    setPreview(null)
  }

  const showPreview = async (): Promise<void> => {
    if (!inspection || !mapping) return
    const sent = mapping
    const res = await step('Comparing with the portfolio…', () =>
      orch.preview(portfolioId, inspection.upload_id, sourceId, sent)
    )
    if (res) {
      setPreview(res)
      setPreviewed(sent)
    }
  }

  const commit = async (): Promise<void> => {
    if (!inspection || !previewed) return
    const res = await step('Importing…', () =>
      orch.commit(
        portfolioId,
        inspection.upload_id,
        sourceId,
        sourceId ? null : label.trim() || null,
        previewed
      )
    )
    if (res) onImported()
  }

  const unanswered =
    inspection && mapping
      ? inspection.columns
          .filter((c) =>
            numberOpen(
              c,
              mapping.columns[c.key] ?? { field: 'extra' },
              numberWhy[c.key],
              inspection.upload_id
            )
          )
          .map((c) => c.key)
      : []

  return (
    <Overlay onClose={onClose} className="modal sheet orch-import" label="Import product list">
      <div className="sheet-head">
        <div className="sheet-head-grow">
          <h3>{sourceId ? 'Import the next delivery' : 'Import a product list'}</h3>
          <p>
            {inspection
              ? `${inspection.file} · ${inspection.records} rows`
              : 'An Excel workbook (.xlsx) or a CSV file, one product per row, column names in the first row.'}
          </p>
        </div>
        <button className="sheet-x" aria-label="Close" onClick={onClose}>
          ✕
        </button>
      </div>
      <div className="orch-import-body">
        {!inspection ? (
          <label className="orch-drop">
            <input
              className="orch-file-input"
              type="file"
              aria-label="Product list file"
              accept=".xlsx,.xlsm,.csv,.tsv,.txt"
              onChange={(e) => void onFile(e.target.files?.[0])}
            />
            <span className="btn">Choose a file…</span>
          </label>
        ) : preview ? (
          <ImportPreview preview={preview} />
        ) : mapping ? (
          <>
            <div className="orch-import-row">
              {inspection.sheets.length > 1 ? (
                <label>
                  Sheet{' '}
                  <select
                    className="orch-select"
                    value={inspection.sheet ?? ''}
                    onChange={(e) => void inspect(inspection.upload_id, e.target.value)}
                  >
                    {inspection.sheets.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
              ) : null}
              {!sourceId ? (
                <label>
                  Name of the list{' '}
                  <input
                    className="orch-input"
                    value={label}
                    maxLength={200}
                    onChange={(e) => setLabel(e.target.value)}
                  />
                </label>
              ) : null}
              <span className="spacer" />
              <button
                className="btn sm ico-label"
                disabled={!!busy}
                onClick={() => void suggest()}
                title="Sends the column names and up to five values of each column to the portfolio’s classification model (Profile tab), in one short request"
              >
                <SparkleIcon /> Suggest with AI
              </button>
            </div>
            <MappingTable
              columns={inspection.columns}
              mapping={mapping}
              why={why}
              numberWhy={numberWhy}
              uploadId={inspection.upload_id}
              onChange={setMapping}
            />
          </>
        ) : null}
        {error ? <div className="wb-error orch-import-error">{error}</div> : null}
      </div>
      <div className="modal-actions">
        {busy ? <span className="orch-progress">{busy}</span> : null}
        <span className="spacer" />
        {preview ? (
          <>
            <button className="btn sm" disabled={!!busy} onClick={() => setPreview(null)}>
              Back to the mapping
            </button>
            <button
              className="btn sm primary"
              disabled={!!busy || preview.stats.rows === preview.stats.invalid}
              onClick={() => void commit()}
            >
              Import
            </button>
          </>
        ) : (
          <>
            {unanswered.length ? (
              <span className="hint-sm">
                Choose the number format for {unanswered.join(', ')} to see the changes.
              </span>
            ) : null}
            <button className="btn sm" onClick={onClose}>
              Cancel
            </button>
            <button
              className="btn sm primary"
              disabled={!!busy || !mapping || unanswered.length > 0}
              onClick={() => void showPreview()}
            >
              Show changes
            </button>
          </>
        )}
      </div>
    </Overlay>
  )
}
