/**
 * The saved versions of a portfolio: the list with what each holds, and from there one version to look at
 * (VersionView.tsx) or a comparison with another version or with today (VersionCompare.tsx). Versions are saved by hand
 * only.
 */
import { useCallback, useEffect, useState } from 'react'

import { AddIcon, PencilIcon, TrashIcon } from '../../components/icons'
import type { ConfirmSpec } from '../ConfirmDialog'
import { localTime } from './api'
import SaveVersion from './SaveVersion'
import { mb } from './StorageLine'
import VersionCompare from './VersionCompare'
import VersionView from './VersionView'
import { TODAY, versionsApi, type VersionList, type VersionRow } from './versionsApi'
import { stateText } from './versionText'

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

type Shown = { view: string } | { compare: string; other: string } | null

export default function VersionsTab({
  portfolioId,
  onConfirm,
  onOpenModel
}: {
  portfolioId: string
  onConfirm: (spec: ConfirmSpec) => void
  onOpenModel: (database: string) => void
}): JSX.Element {
  const [list, setList] = useState<VersionList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [form, setForm] = useState<{ version?: VersionRow } | null>(null)
  const [shown, setShown] = useState<Shown>(null)

  const load = useCallback(() => {
    versionsApi
      .list(portfolioId)
      .then(setList)
      .catch((e: unknown) => setError(message(e)))
  }, [portfolioId])
  useEffect(load, [load])

  const askDelete = (v: VersionRow): void =>
    onConfirm({
      title: `Delete the version “${v.name}”?`,
      message:
        'What it holds of the products and models of that time is gone for good. The portfolio, its models ' +
        'and its other versions stay as they are.',
      confirmLabel: 'Delete version',
      danger: true,
      onConfirm: () => {
        setNotice(null)
        void versionsApi
          .delete(v.id)
          .then(load)
          .catch((e: unknown) => setError(message(e)))
      }
    })

  if (!list)
    return (
      <div className="orch-results">
        <p className="empty">{error ?? 'Loading…'}</p>
      </div>
    )
  const back = (): void => setShown(null)
  if (shown && 'view' in shown)
    return (
      <VersionView
        versionId={shown.view}
        onBack={back}
        onCompare={() => setShown({ compare: shown.view, other: TODAY })}
        onOpenModel={onOpenModel}
      />
    )
  if (shown)
    return (
      <VersionCompare
        versions={list.versions}
        versionId={shown.compare}
        other={shown.other}
        onChoose={(compare, other) => setShown({ compare, other })}
        onBack={back}
      />
    )
  return (
    <div className="orch-results" role="region" aria-label="Versions">
      <div className="orch-review-bar">
        <span className="hint-sm">
          A version keeps the whole portfolio as it is at one moment, so its models of then can still be
          looked at and compared after they are brought up to date.
        </span>
        <span className="spacer" />
        <button
          className="btn sm primary ico-label"
          disabled={!list.models}
          title={list.models ? undefined : 'There is no finished model to keep yet'}
          onClick={() => setForm({})}
        >
          <AddIcon /> Save version …
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {notice ? (
        <p className="hint-sm" role="status">
          {notice}
        </p>
      ) : null}
      {list.versions.length ? (
        <div className="orch-table-wrap">
          <table className="orch-table orch-version-table" aria-label="Saved versions">
            <thead>
              <tr>
                <th>Name</th>
                <th>Saved</th>
                <th>Products</th>
                <th>Models</th>
                <th title="What only this version holds, and deleting it gives back">Size</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.versions.map((v) => (
                <tr key={v.id}>
                  <td className="orch-version-name">
                    <b>{v.name}</b>
                    {v.note ? <div className="hint-sm">{v.note}</div> : null}
                  </td>
                  <td>{localTime(v.created_at)}</td>
                  <td className="orch-num">{v.products.toLocaleString('en')}</td>
                  <td
                    className="orch-num"
                    title={Object.entries(v.counts)
                      .map(([s, n]) => `${stateText(s)}: ${n.toLocaleString('en')}`)
                      .join('\n')}
                  >
                    {v.models.toLocaleString('en')}
                  </td>
                  <td className="orch-num">{v.bytes ? mb(v.bytes) : '—'}</td>
                  <td>
                    <div className="orch-version-actions">
                      <button
                        className="btn sm"
                        aria-label={`Open version ${v.name}`}
                        onClick={() => setShown({ view: v.id })}
                      >
                        Open
                      </button>
                      <button
                        className="btn sm"
                        aria-label={`Compare version ${v.name}`}
                        onClick={() => setShown({ compare: v.id, other: TODAY })}
                      >
                        Compare
                      </button>
                      <button
                        className="act-icon"
                        aria-label={`Rename version ${v.name}`}
                        title="Rename version"
                        onClick={() => setForm({ version: v })}
                      >
                        <PencilIcon />
                      </button>
                      <button
                        className="act-icon danger"
                        aria-label={`Delete version ${v.name}`}
                        title="Delete version"
                        onClick={() => askDelete(v)}
                      >
                        <TrashIcon />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="orch-empty">
          {list.models
            ? 'No version is saved yet. Save one before the models are brought up to date to a new product list.'
            : 'No version is saved yet. There is something to keep once the first model is finished.'}
        </p>
      )}
      {form ? (
        <SaveVersion
          portfolioId={portfolioId}
          list={list}
          version={form.version}
          onClose={() => setForm(null)}
          onSaved={(_v, said) => {
            setForm(null)
            setNotice(said)
            load()
          }}
        />
      ) : null}
    </div>
  )
}
