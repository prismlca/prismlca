/**
 * Importing a product list, in three steps: choose the file, confirm how its columns map to product
 * fields (or ask the model for a proposal, after choosing which columns it gets), see what the import would change — then import exactly what was shown. The next delivery of the
 * same list starts from the mapping it had last time. A quantity or supplier value column whose
 * values read two ways ("1.000 g") and do not show which holds the changes back until the person chooses its number format.
 */
import { useState } from 'react'

import Overlay from '../../components/Overlay'
import { SparkleIcon } from '../../components/icons'
import { PHOTO_FIELD, PRODUCT_FIELDS, isSupplierField } from '../../../../shared/orchestration'
import {
  orch,
  readBase64,
  type Inspection,
  type Mapping,
  type NumberWhy,
  type Preview,
  type SupplierImport
} from './api'
import { categorySpec } from './categorySpec'
import { columnsForModel, withheld } from './confidentialColumns'
import ImportPreview from './ImportPreview'
import ImportRefusals from './ImportRefusals'
import MappingTable, { keyOptions } from './MappingTable'
import { numberOpen, numberSpec } from './numberFormat'
import SuggestColumns from './SuggestColumns'
import { keptUnitColumn, settledUnitColumns } from './unitColumn'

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

const IMPORTING = 'Importing…'

/** The fields only one column can feed; categories may have several. */
const ONE_COLUMN = new Set<string>([
  ...PRODUCT_FIELDS.map((f) => f.id).filter((id) => id !== 'category'),
  PHOTO_FIELD
])

export default function ImportSheet({ portfolioId, sourceId, onClose, onImported }: Props): JSX.Element {
  const [inspection, setInspection] = useState<Inspection | null>(null)
  const [mapping, setMapping] = useState<Mapping | null>(null)
  const [why, setWhy] = useState<Record<string, string>>({})
  const [numberWhy, setNumberWhy] = useState<Record<string, NumberWhy>>({})
  const [label, setLabel] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  // The mapping the shown changes were computed with: the import takes exactly that one.
  const [previewed, setPreviewed] = useState<Mapping | null>(null)
  // The person is choosing which columns the model gets for its proposal.
  const [choosing, setChoosing] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [refused, setRefused] = useState<SupplierImport | null>(null)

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
    setChoosing(false)
  }

  const onFile = async (file: File | undefined): Promise<void> => {
    if (!file) return
    setLabel((cur) => cur || file.name.replace(/\.[^.]+$/, ''))
    const uploaded = await step('Uploading…', async () =>
      orch.upload(portfolioId, file.name, await readBase64(file))
    )
    if (uploaded) await inspect(uploaded.upload_id, null)
  }

  const suggest = async (ticked: ReadonlySet<string>): Promise<void> => {
    if (!inspection || !mapping) return
    const kept = withheld(inspection.columns, mapping, ticked)
    setMapping(kept)
    setWhy((cur) => ({
      ...cur,
      ...Object.fromEntries(
        Object.keys(kept.columns)
          .filter((k) => kept.columns[k] !== mapping.columns[k])
          .map((k) => [k, 'withheld'])
      )
    }))
    const sent = columnsForModel(inspection.columns, kept, ticked)
    const advice = await step('Asking the model…', () =>
      window.prism.orchestration.suggestMapping(portfolioId, sent)
    )
    setChoosing(false)
    if (!advice) return
    if (advice.error) {
      setError(advice.error)
      return
    }
    // The model sees five values of a column and says nothing about its path order or number format: a
    // column that is a category already keeps the order it has, a new one takes the order read from all its
    // values; a number format chosen stays, else a quantity takes the one its values show. A unit column stays where
    // the model names no unit, and goes where its column feeds a field now.
    setMapping((cur) => {
      if (!cur) return cur
      // A field that a column the model never saw holds stays with it.
      const sentKeys = new Set(sent.map((c) => c.key))
      const held = new Set(
        Object.entries(cur.columns)
          .filter(([label, spec]) => !sentKeys.has(label) && ONE_COLUMN.has(spec.field))
          .map(([, spec]) => spec.field)
      )
      // A column a person gave a part of the supplier value keeps it: the model never saw its values.
      const advised = Object.entries(advice.columns)
        .filter(([label, spec]) => !isSupplierField(cur.columns[label]?.field ?? '') && !held.has(spec.field))
        .map(([label, spec]) => {
          const had = cur.columns[label]
          const column = inspection.columns.find((c) => c.key === label)
          if (spec.field !== 'category')
            return [
              label,
              {
                ...(spec.unit || spec.unit_column ? {} : keptUnitColumn(spec.field, had)),
                ...spec,
                ...numberSpec(column, spec.field, had, numberWhy[label])
              }
            ]
          const level = spec.level ?? 1
          return [
            label,
            had?.field === 'category'
              ? { ...had, level }
              : { ...categorySpec(column, level), ...numberSpec(column, 'category', had, numberWhy[label]) }
          ]
        })
      const next = {
        ...cur,
        columns: settledUnitColumns({ ...cur.columns, ...Object.fromEntries(advised) })
      }
      const valid = new Set(keyOptions(next).map((k) => k.id))
      return { ...next, key: (advice.key.length ? advice.key : cur.key).filter((k) => valid.has(k)) }
    })
    setWhy((cur) => ({
      ...cur,
      ...Object.fromEntries(
        Object.keys(advice.columns)
          .filter((k) => !isSupplierField(mapping.columns[k]?.field ?? ''))
          .map((k) => [k, 'model'])
      )
    }))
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
    const res = await step(IMPORTING, () =>
      orch.commit(
        portfolioId,
        inspection.upload_id,
        sourceId,
        sourceId ? null : label.trim() || null,
        previewed
      )
    )
    if (!res) return
    if (res.supplier?.skipped) setRefused(res.supplier)
    else onImported()
  }
  // While the import writes the sheet stays: what it refuses is shown here. Once imported, closing it in any way is
  // the import's end, and the list behind it is read again.
  const importing = busy === IMPORTING
  const close = importing ? () => undefined : refused ? onImported : onClose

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
    <Overlay onClose={close} className="modal sheet orch-import" label="Import product list">
      <div className="sheet-head">
        <div className="sheet-head-grow">
          <h3>{sourceId ? 'Import the next delivery' : 'Import a product list'}</h3>
          <p>
            {inspection
              ? `${inspection.file} · ${inspection.records} rows`
              : 'An Excel workbook (.xlsx) or a CSV file, one product per row, column names in the first row.'}
          </p>
        </div>
        <button className="sheet-x" aria-label="Close" disabled={importing} onClick={close}>
          ✕
        </button>
      </div>
      <div className="orch-import-body">
        {refused ? (
          <ImportRefusals supplier={refused} />
        ) : !inspection ? (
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
          <ImportPreview portfolioId={portfolioId} preview={preview} />
        ) : mapping && choosing ? (
          <SuggestColumns
            columns={inspection.columns}
            mapping={mapping}
            busy={!!busy}
            onSend={(ticked) => void suggest(ticked)}
            onCancel={() => setChoosing(false)}
          />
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
                onClick={() => setChoosing(true)}
                title="First you choose which columns the model may see. Then their names and up to five values of each go to the portfolio’s classification model (Profile tab), in one short request"
              >
                <SparkleIcon /> Suggest with AI
              </button>
            </div>
            <MappingTable
              columns={inspection.columns}
              mapping={mapping}
              why={why}
              numberWhy={numberWhy}
              lostUnits={inspection.suggestion.lost_units ?? {}}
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
        {refused ? (
          <button className="btn sm primary" onClick={onImported}>
            Close
          </button>
        ) : preview ? (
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
              disabled={!!busy || !mapping || choosing || unanswered.length > 0}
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
