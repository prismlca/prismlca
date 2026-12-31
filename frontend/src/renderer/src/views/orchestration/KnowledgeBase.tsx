/**
 * The portfolio's knowledge base: the decisions that hold for many products, written by the batch's
 * workers and by you, valid the moment they are written. Entries the followers added after their family's
 * pilots were released stand in a group of their own until you have read them ("Not seen yet") —
 * what the pilots wrote you saw at their release. An entry opens under its row with its history and the models
 * that used it; you correct or withdraw it there. Contradictions that models' re-checks named stand above the
 * list until they are resolved (KnowledgeConflicts.tsx). A new entry of your own holds for every family unless you name one.
 */
import { Fragment, useEffect, useRef, useState } from 'react'

import { AddIcon } from '../../components/icons'
import KnowledgeEntryPanel from './KnowledgeEntryPanel'
import KnowledgeConflicts from './KnowledgeConflicts'
import Pager from './Pager'
import SortingBar from './SortingBar'
import {
  isRefused,
  knowledgeApi,
  readableText,
  scopeText,
  valueText,
  type KnowledgeConflict,
  type KnowledgeEntry
} from './knowledgeApi'
import type { WorkOrderSeed } from './workOrderApi'
import type { ConfirmSpec } from '../ConfirmDialog'
import { PROVIDER_CAPS } from '../../../../shared/providerCaps'
import { useAppSettings } from '../../lib/appSettings'

interface Props {
  portfolioId: string
  onGoToChat: (database: string, chatId: string) => void
  /** Start a work order over the models that used an entry. */
  onWorkOrder?: (seed: WorkOrderSeed) => void
  onOpenProfile?: () => void
  /** Asks before entries are sorted by family; without it the page offers no sorting. */
  onConfirm?: (spec: ConfirmSpec) => void
  /** Counts the changes of the fixed rules beside it: each may end a contradiction. */
  rulesWritten?: number
  /** How many contradictions wait for a person, for the tab's label. */
  onConflicts?: (count: number) => void
  /** An entry to open, asked for elsewhere on the page (a work order). */
  show?: { id: string } | null
}

const EMPTY = { topic: '', statement: '', basis: '', family: '', estimated: true }
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export default function KnowledgeBase({
  portfolioId,
  onGoToChat,
  onWorkOrder,
  onOpenProfile,
  onConfirm,
  rulesWritten,
  onConflicts,
  show
}: Props): JSX.Element {
  const provider = PROVIDER_CAPS[useAppSettings().provider ?? 'openrouter']?.name
  const [conflicts, setConflicts] = useState<KnowledgeConflict[]>([])
  const [entries, setEntries] = useState<KnowledgeEntry[] | null>(null)
  const [unseen, setUnseen] = useState(0)
  const [group, setGroup] = useState<'unseen' | null>(null)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<string | null>(show?.id ?? null)
  const [adding, setAdding] = useState<typeof EMPTY | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [offset, setOffset] = useState(0)
  const [total, setTotal] = useState(0)
  const [limit, setLimit] = useState(200)

  const load = async (at = offset): Promise<void> => {
    try {
      const shown = await knowledgeApi.list(portfolioId, query, group, at)
      setEntries(shown.entries)
      setUnseen(shown.unseen)
      setTotal(shown.total)
      setLimit(shown.limit)
      setOffset(at)
    } catch (e) {
      setError(message(e))
    }
  }

  const loadConflicts = async (): Promise<void> => {
    try {
      const found = (await knowledgeApi.conflicts(portfolioId)).conflicts
      setConflicts(found)
      onConflicts?.(found.length)
    } catch (e) {
      setError(message(e))
    }
  }

  useEffect(() => {
    void loadConflicts()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [portfolioId, rulesWritten])

  // An entry opened from a contradiction stands far below it: brought into view.
  const base = useRef<HTMLElement>(null)
  const [shown, setShown] = useState<{ id: string } | null>(null)
  useEffect(() => {
    if (shown) base.current?.querySelector('tr.on, .orch-knowledge-off')?.scrollIntoView?.({ block: 'start' })
  }, [shown])
  // One asked for from elsewhere: once the list stands, for the entry moves under its row then.
  const listed = entries !== null
  useEffect(() => {
    if (show && listed) setShown(show)
  }, [show, listed])

  const contradicted = (id: string): string =>
    conflicts
      .filter((c) => c.entry.name === id || c.other.name === id)
      .map((c) => (c.entry.name === id ? c.other.label : c.entry.label))
      .join(', ')

  // A search waits for a pause in typing; a new search or group starts at the first page.
  useEffect(() => {
    const t = setTimeout(() => void load(0), query ? 250 : 0)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [portfolioId, group, query])

  const markSeen = async (ids: string[] | null): Promise<void> => {
    try {
      await knowledgeApi.seen(portfolioId, ids)
      await load()
    } catch (e) {
      setError(message(e))
    }
  }

  const add = async (): Promise<void> => {
    if (!adding) return
    try {
      const out = await knowledgeApi.write(portfolioId, {
        topic: adding.topic,
        statement: adding.statement,
        basis: adding.basis,
        estimated: adding.estimated,
        scope: { family: adding.family.trim() || 'all' }
      })
      if (isRefused(out))
        return setError(`${out.refused} ${out.entries.map((e) => `${e.id}: ${e.topic}`).join('; ')}`)
      setAdding(null)
      setOpen(out.entry.id)
      await load()
    } catch (e) {
      setError(message(e))
    }
  }

  // An entry opens where it was clicked, under its own row; one not on this page opens above the list.
  const panel = (id: string): JSX.Element => (
    <KnowledgeEntryPanel
      id={id}
      onChanged={() => {
        void load()
        void loadConflicts()
      }}
      onClose={() => setOpen(null)}
      onGoToChat={onGoToChat}
      onWorkOrder={onWorkOrder}
    />
  )

  return (
    <section ref={base} className="orch-knowledge" role="region" aria-label="Knowledge base">
      <h4>Knowledge base</h4>
      <p className="hint-sm">
        Decisions that hold for many products — a material, a typical share, a route, a dataset choice. The
        batch&apos;s workers write and apply them; a correction names every model built on the old version.
      </p>
      <KnowledgeConflicts
        portfolioId={portfolioId}
        conflicts={conflicts}
        onOpen={(id) => {
          setOpen(id)
          setShown({ id })
        }}
        onOpenProfile={onOpenProfile}
        onGoToChat={onGoToChat}
        onSettled={() => void loadConflicts()}
      />
      {onConfirm ? (
        <SortingBar
          portfolioId={portfolioId}
          version={entries}
          provider={provider}
          onConfirm={onConfirm}
          onSorted={() => void load()}
          onError={setError}
        />
      ) : null}
      <div className="orch-knowledge-bar">
        <input
          className="orch-input"
          aria-label="Search knowledge"
          placeholder="Search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="seg" role="group" aria-label="Knowledge shown">
          <button className={`seg-btn${group === null ? ' on' : ''}`} onClick={() => setGroup(null)}>
            All
          </button>
          <button className={`seg-btn${group === 'unseen' ? ' on' : ''}`} onClick={() => setGroup('unseen')}>
            Not seen yet{unseen ? ` (${unseen})` : ''}
          </button>
        </div>
        {group === 'unseen' && unseen ? (
          <button className="btn sm" onClick={() => void markSeen(null)}>
            Mark all as seen
          </button>
        ) : null}
        <span className="spacer" />
        <button
          className="btn sm ico-label"
          aria-label="New knowledge entry"
          onClick={() => setAdding(EMPTY)}
        >
          <AddIcon /> Entry
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {adding ? (
        <div className="orch-knowledge-form" role="group" aria-label="New knowledge entry">
          {(
            [
              ['topic', 'Topic', 'The question it answers, in a few words'],
              ['statement', 'Statement', 'The answer'],
              ['basis', 'Basis', 'Why it holds, and where it comes from'],
              ['family', 'Family', 'Empty: every family']
            ] as const
          ).map(([key, label, hint]) => (
            <label key={key} className="orch-field">
              <span>{label}</span>
              <input
                className="orch-input wide"
                aria-label={`Entry ${label.toLowerCase()}`}
                placeholder={hint}
                value={adding[key]}
                onChange={(e) => setAdding({ ...adding, [key]: e.target.value })}
              />
            </label>
          ))}
          <label className="orch-toggle">
            <input
              type="checkbox"
              checked={adding.estimated}
              onChange={(e) => setAdding({ ...adding, estimated: e.target.checked })}
            />{' '}
            An estimate
          </label>
          <div className="orch-knowledge-actions">
            <button className="btn sm primary" onClick={() => void add()}>
              Add entry
            </button>
            <button className="btn sm" onClick={() => setAdding(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {open && !entries?.some((e) => e.id === open) ? (
        <div className="orch-knowledge-off">{panel(open)}</div>
      ) : null}
      {entries === null ? (
        <p className="empty">Loading…</p>
      ) : !entries.length ? (
        <p className="empty">
          {group
            ? 'Nothing new from followers.'
            : 'No entries yet: the pilots of a batch run write the first ones.'}
        </p>
      ) : (
        <table className="orch-table orch-knowledge-table" aria-label="Knowledge entries">
          <thead>
            <tr>
              <th>Entry</th>
              <th>Topic and statement</th>
              <th>Value</th>
              <th>Holds for</th>
              <th>By</th>
              <th className="orch-num">Models</th>
              {group ? <th /> : null}
            </tr>
          </thead>
          <tbody>
            {entries.map((e) => (
              <Fragment key={e.id}>
                <tr
                  className={`${open === e.id ? 'on' : ''}${e.state === 'withdrawn' ? ' gone' : ''}`}
                  onClick={() => setOpen(open === e.id ? null : e.id)}
                >
                  <td>
                    <button
                      className="link-btn"
                      aria-label={`Open knowledge entry ${e.id}`}
                      aria-expanded={open === e.id}
                    >
                      {e.id}
                    </button>{' '}
                    <span className="hint-sm">v{e.version}</span>
                  </td>
                  <td className="orch-knowledge-text">
                    <b>{e.topic}</b>
                    {e.estimated ? <span className="orch-chip">Estimate</span> : null}
                    {e.objection?.open ? (
                      <span className="orch-chip warn">Breaks {e.objection.setting}</span>
                    ) : null}
                    {contradicted(e.id) ? (
                      <span className="orch-chip warn">Contradicts {contradicted(e.id)}</span>
                    ) : null}
                    {/* Cut to three lines: the whole text is in the entry, which opens under the row. */}
                    <div className="orch-clamp cut" style={{ WebkitLineClamp: 3 }}>
                      {readableText(e.statement, e.datasets)}
                    </div>
                  </td>
                  <td>{valueText(e)}</td>
                  <td>{scopeText(e.scope, e.reach)}</td>
                  <td>{e.author.label ?? e.author.kind ?? ''}</td>
                  <td className="orch-num">{e.uses ?? 0}</td>
                  {group ? (
                    <td>
                      <button
                        className="link-btn"
                        aria-label={`Mark ${e.id} as seen`}
                        onClick={(ev) => {
                          ev.stopPropagation()
                          void markSeen([e.id])
                        }}
                      >
                        Seen
                      </button>
                    </td>
                  ) : null}
                </tr>
                {open === e.id ? (
                  <tr className="orch-knowledge-open">
                    <td colSpan={group ? 7 : 6}>{panel(e.id)}</td>
                  </tr>
                ) : null}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
      <Pager offset={offset} limit={limit} total={total} what="entries" onPage={(at) => void load(at)} />
    </section>
  )
}
