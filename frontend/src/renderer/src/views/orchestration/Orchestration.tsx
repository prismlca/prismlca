/**
 * The orchestration page: a workspace's portfolios — product lists brought in from a file, sorted into
 * a tree and into product families — with their batch runs, the review queue and results of the models
 * those built, the footprint of everything sold, its saved versions, the profile and the fixed rules a portfolio will be modelled by, and the knowledge its
 * batch runs have gathered. Experimental, behind its switch (Settings → General); nothing here writes a
 * model.
 */
import { useCallback, useEffect, useState } from 'react'

import { useAppSettings } from '../../lib/appSettings'
import { AddIcon, PencilIcon, TrashIcon } from '../../components/icons'
import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import { orch, type Portfolio } from './api'
import AssortmentTab from './AssortmentTab'
import KnowledgeBase from './KnowledgeBase'
import PortfolioTab from './PortfolioTab'
import ProfileTab from './ProfileTab'
import ResultsTab from './ResultsTab'
import ReviewQueue, { queueCount } from './ReviewQueue'
import { knowledgeApi } from './knowledgeApi'
import { reviewApi } from './reviewApi'
import RulesTab from './RulesTab'
import RunsTab from './RunsTab'
import VersionsTab from './VersionsTab'
import WorkOrdersTab from './WorkOrdersTab'
import { savedVersions } from './versionText'
import type { WorkOrderSeed } from './workOrderApi'

type Tab =
  | 'products'
  | 'orders'
  | 'runs'
  | 'review'
  | 'results'
  | 'assortment'
  | 'versions'
  | 'profile'
  | 'knowledge'

/** The portfolio last open, kept while the app runs so another page and back lands on it again. */
let lastOpen: string | null = null

export default function Orchestration({
  project,
  onGoToChat,
  onOpenModel
}: {
  project: string
  /** Open a model with one of its chats: a batch run's product, live. */
  onGoToChat: (database: string, chatId: string) => void
  /** Show a model that has just been made: the copy of one from a saved version. */
  onOpenModel: (database: string) => void
}): JSX.Element {
  const enabled = useAppSettings().orchestrationEnabled === true
  const [portfolios, setPortfolios] = useState<Portfolio[] | null>(null)
  const [openId, setOpenId] = useState<string | null>(lastOpen)
  const [tab, setTab] = useState<Tab>('products')
  /** A new work order asked for from elsewhere on the page, with its filter. */
  /** The knowledge entry a work order's page sent to the Knowledge tab; opening a tab by hand forgets it, and
   *  another portfolio does not show it. */
  const [entryShown, setEntryShown] = useState<{ id: string; portfolio: string } | null>(null)
  const [orderSeed, setOrderSeed] = useState<WorkOrderSeed | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [naming, setNaming] = useState<{ id: string | null; name: string } | null>(null)
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)
  /** What waits for a person in the open portfolio, for the tab's label. */
  const [waiting, setWaiting] = useState<number | null>(null)

  /** Contradictions in its knowledge base that wait for a person, for that tab's label. */
  const [conflicts, setConflicts] = useState(0)
  const [rulesWritten, setRulesWritten] = useState(0)

  const reload = useCallback(async (): Promise<void> => {
    try {
      const res = await orch.portfolios()
      setPortfolios(res.portfolios)
      setOpenId((cur) => {
        const next = res.portfolios.some((p) => p.id === cur) ? cur : (res.portfolios[0]?.id ?? null)
        lastOpen = next
        return next
      })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    if (!enabled) return
    setPortfolios(null)
    void reload()
  }, [enabled, project, reload])

  const open = portfolios?.find((p) => p.id === openId) ?? null

  // The review and the knowledge tab say how much waits; read again on every tab change (a run may have published meanwhile).
  useEffect(() => {
    if (!enabled || !openId) return
    let live = true
    reviewApi
      .queue(openId, { limit: 0 })
      .then((q) => live && setWaiting(queueCount(q)))
      .catch(() => live && setWaiting(null))
    knowledgeApi
      .conflicts(openId)
      .then((k) => live && setConflicts(k.conflicts.length))
      .catch(() => live && setConflicts(0))
    return () => {
      live = false
    }
  }, [enabled, openId, tab])

  const saveName = async (): Promise<void> => {
    if (!naming) return
    const name = naming.name.trim()
    if (!name) {
      setNaming(null)
      return
    }
    try {
      if (naming.id) await orch.renamePortfolio(naming.id, name)
      else {
        const made = await orch.createPortfolio(name)
        lastOpen = made.id
        setOpenId(made.id)
      }
      setNaming(null)
      setError(null)
      await reload()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const askDelete = (p: Portfolio): void =>
    setConfirm({
      title: `Delete the portfolio “${p.name}”?`,
      message:
        `Its ${p.products} products, their tree, families, profile and rules are deleted, along with the ` +
        `files imported into it${savedVersions(p.versions)}. No model is touched.`,
      confirmLabel: 'Delete portfolio',
      danger: true,
      onConfirm: () => {
        void orch
          .deletePortfolio(p.id)
          .then(reload)
          .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      }
    })

  if (!enabled) {
    return (
      <div className="view orch-view">
        <div className="view-head">
          <h2>Orchestration</h2>
        </div>
        <p className="empty">
          The orchestration mode is switched off. Switch it on under Settings → General → Experimental.
        </p>
      </div>
    )
  }

  const nameField = naming ? (
    <span className="orch-name-edit">
      <input
        className="orch-input"
        autoFocus
        aria-label="Portfolio name"
        placeholder="Portfolio name"
        value={naming.name}
        maxLength={200}
        onChange={(e) => setNaming({ ...naming, name: e.target.value })}
        onKeyDown={(e) => {
          if (e.key === 'Enter') void saveName()
          if (e.key === 'Escape') setNaming(null)
        }}
      />
      <button className="btn sm primary" onClick={() => void saveName()}>
        {naming.id ? 'Rename' : 'Create'}
      </button>
      <button className="btn sm" onClick={() => setNaming(null)}>
        Cancel
      </button>
    </span>
  ) : null

  return (
    <div className="view orch-view">
      <div className="view-head">
        <h2>
          Orchestration <span className="orch-exp">Experimental</span>
        </h2>
        <div className="srow">
          {portfolios && portfolios.length > 0 && !naming ? (
            <>
              <select
                className="orch-select"
                aria-label="Portfolio"
                value={openId ?? ''}
                onChange={(e) => {
                  lastOpen = e.target.value
                  setOpenId(e.target.value)
                }}
              >
                {portfolios.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
              {open ? (
                <>
                  <button
                    className="act-icon"
                    aria-label="Rename portfolio"
                    title="Rename portfolio"
                    onClick={() => setNaming({ id: open.id, name: open.name })}
                  >
                    <PencilIcon />
                  </button>
                  <button
                    className="act-icon danger"
                    aria-label="Delete portfolio"
                    title="Delete portfolio"
                    onClick={() => askDelete(open)}
                  >
                    <TrashIcon />
                  </button>
                </>
              ) : null}
            </>
          ) : null}
          {nameField ?? (
            <button className="btn ico-label" onClick={() => setNaming({ id: null, name: '' })}>
              <AddIcon /> Portfolio
            </button>
          )}
        </div>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}

      {portfolios === null ? (
        <p className="empty">Loading…</p>
      ) : !open ? (
        <div className="orch-blank">
          <h3>Model a whole product range</h3>
          <p>
            A portfolio holds a product list from a spreadsheet: every product with its data, sorted into a
            tree and into product families that are modelled alike. Importing the list again shows what
            changed since. Models are built only when you choose Build models.
          </p>
          <button className="btn primary ico-label" onClick={() => setNaming({ id: null, name: '' })}>
            <AddIcon /> Create a portfolio
          </button>
        </div>
      ) : (
        <>
          <div className="rtabs rail-tabs orch-tabs" role="tablist">
            {(
              [
                ['products', 'Products'],
                ['orders', 'Work orders'],
                ['runs', 'Runs'],
                ['review', waiting ? `Review queue (${waiting})` : 'Review queue'],
                ['results', 'Results'],
                ['assortment', 'Assortment'],
                ['versions', 'Versions'],
                ['profile', 'Profile'],
                ['knowledge', conflicts ? `Knowledge (${conflicts})` : 'Knowledge']
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                role="tab"
                className={`rtab${tab === key ? ' on' : ''}`}
                aria-selected={tab === key}
                onClick={() => {
                  setEntryShown(null)
                  setTab(key)
                }}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === 'products' ? (
            <PortfolioTab
              key={open.id}
              portfolio={open}
              onChanged={() => void reload()}
              onOpenRuns={() => setTab('runs')}
            />
          ) : tab === 'orders' ? (
            <WorkOrdersTab
              key={open.id}
              portfolioId={open.id}
              seed={orderSeed}
              onSeedUsed={() => setOrderSeed(null)}
              onOpenRuns={() => setTab('runs')}
              onOpenEntry={(id) => {
                setEntryShown({ id, portfolio: open.id })
                setTab('knowledge')
              }}
              onConfirm={setConfirm}
            />
          ) : tab === 'runs' ? (
            <RunsTab key={open.id} portfolioId={open.id} onGoToChat={onGoToChat} />
          ) : tab === 'review' ? (
            <ReviewQueue
              key={open.id}
              portfolioId={open.id}
              onGoToChat={onGoToChat}
              onOpenRuns={() => setTab('runs')}
              onCount={setWaiting}
            />
          ) : tab === 'results' ? (
            <ResultsTab key={open.id} portfolioId={open.id} onGoToChat={onGoToChat} />
          ) : tab === 'assortment' ? (
            <AssortmentTab key={open.id} portfolioId={open.id} onGoToChat={onGoToChat} />
          ) : tab === 'versions' ? (
            <VersionsTab
              key={open.id}
              portfolioId={open.id}
              onConfirm={setConfirm}
              onOpenModel={onOpenModel}
            />
          ) : tab === 'profile' ? (
            <ProfileTab key={open.id} portfolioId={open.id} />
          ) : (
            <div className="orch-knowledge-tab" key={open.id}>
              <RulesTab portfolioId={open.id} onWritten={() => setRulesWritten((n) => n + 1)} />
              <KnowledgeBase
                portfolioId={open.id}
                onGoToChat={onGoToChat}
                onConfirm={setConfirm}
                onOpenProfile={() => setTab('profile')}
                onConflicts={setConflicts}
                rulesWritten={rulesWritten}
                show={entryShown?.portfolio === open.id ? entryShown : null}
                onWorkOrder={(seed) => {
                  setOrderSeed(seed)
                  setTab('orders')
                }}
              />
            </div>
          )}
        </>
      )}
      {confirm ? <ConfirmDialog spec={confirm} onClose={() => setConfirm(null)} /> : null}
    </div>
  )
}
