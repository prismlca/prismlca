/**
 * A portfolio's products: where the list came from and the import of its next delivery, the tree, the
 * product table with its filters and actions, and the open product.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { ImportIcon } from '../../components/icons'
import {
  CLASSIFICATIONS,
  localTime,
  orch,
  type Classification,
  type Portfolio,
  type ProductQuery,
  type ProductRow,
  type TreeNode
} from './api'
import BuildDialog from './BuildDialog'
import ClassifyBar from './ClassifyBar'
import PhotoBar from './PhotoBar'
import ImportSheet from './ImportSheet'
import ProductDetail from './ProductDetail'
import ProductTable, { STATE_LABEL } from './ProductTable'
import ProductTree, { type NodeFilter } from './ProductTree'
import RunStrip from './RunStrip'
import SelectionActions from './SelectionActions'
import SortIntoFolders from './SortIntoFolders'
import { useBuildRun } from './useBuildRun'
import { useScores } from './useScores'

const PAGE = 200

interface Props {
  portfolio: Portfolio
  /** Counts or sources changed: the page reloads the portfolio list. */
  onChanged: () => void
  /** Open the Runs tab. */
  onOpenRuns: () => void
}

export default function PortfolioTab({ portfolio, onChanged, onOpenRuns }: Props): JSX.Element {
  const [tree, setTree] = useState<{ nodes: TreeNode[]; unplaced: number }>({ nodes: [], unplaced: 0 })
  const [node, setNode] = useState<NodeFilter>('all')
  const [q, setQ] = useState('')
  const [state, setState] = useState<Classification | ''>('')
  const [missingOnly, setMissingOnly] = useState(false)
  const [behindOnly, setBehindOnly] = useState(false)
  const [pilotsOnly, setPilotsOnly] = useState(false)
  const [rows, setRows] = useState<ProductRow[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [openId, setOpenId] = useState<string | null>(null)
  const [rev, setRev] = useState(0)
  const [importFor, setImportFor] = useState<{ sourceId: string | null } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [runRev, setRunRev] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  const shownIds = useMemo(
    () => [...rows.map((r) => r.id), ...(openId && !rows.some((r) => r.id === openId) ? [openId] : [])],
    [rows, openId]
  )
  const review = useScores(portfolio.id, rev + runRev, shownIds)

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))

  const filter = useMemo<ProductQuery>(
    () => ({
      node: node === 'all' ? null : node,
      q: q.trim(),
      classification: state || null,
      delivery: missingOnly ? 'missing' : null,
      family_behind: behindOnly || null,
      pilots: pilotsOnly || null
    }),
    [node, q, state, missingOnly, behindOnly, pilotsOnly]
  )

  /** One page of the filter's products; a page past the end (products went away) falls back to the last. */
  const load = useCallback(
    async (at = 0): Promise<void> => {
      setLoading(true)
      try {
        let res = await orch.products(portfolio.id, { ...filter, offset: at, limit: PAGE })
        if (at > 0 && at >= res.total) {
          at = Math.max(0, Math.floor((res.total - 1) / PAGE) * PAGE)
          res = await orch.products(portfolio.id, { ...filter, offset: at, limit: PAGE })
        }
        setRows(res.products)
        setTotal(res.total)
        setOffset(at)
      } catch (e) {
        fail(e)
      } finally {
        setLoading(false)
      }
    },
    [portfolio.id, filter]
  )
  const offsetNow = useRef(0)
  useEffect(() => {
    offsetNow.current = offset
  }, [offset])
  /** The page on screen again, where it is — what a run's progress or an action changed. */
  const reloadPage = useCallback((): Promise<void> => load(offsetNow.current), [load])

  const loadTree = useCallback(async (): Promise<void> => {
    try {
      setTree(await orch.tree(portfolio.id))
    } catch (e) {
      fail(e)
    }
  }, [portfolio.id])

  // Typing in the search box waits a moment before it asks.
  useEffect(() => {
    const t = setTimeout(() => void load(0), q ? 250 : 0)
    return () => clearTimeout(t)
  }, [load, q])
  useEffect(() => {
    void loadTree()
  }, [loadTree])

  /** Something changed products: reload all three views of them. */
  const refresh = async (): Promise<void> => {
    await Promise.all([reloadPage(), loadTree()])
    setRev((r) => r + 1)
    onChanged()
  }

  const act = (fn: () => Promise<unknown>): void => {
    void fn()
      .then(() => {
        setSelected(new Set())
        return refresh()
      })
      .catch(fail)
  }

  /** Build models for the checked products: one batch run, started in the main process. */
  const build = useBuildRun(portfolio.id, {
    started: (out) => {
      if (out.error) setError(out.error)
      else if (out.skipped)
        setNotice(
          `${out.skipped} of the selected products are left out: their model is ready for review or accepted, or a batch run that has not ended holds them.`
        )
      if (out.runId) setSelected(new Set())
      setRunRev((r) => r + 1)
    },
    failed: fail
  })

  const source = portfolio.sources[0] ?? null
  const last = source?.last_import

  return (
    <div className="orch-products">
      <div className="orch-source">
        {source ? (
          <span>
            <b>{source.label}</b> · {source.products} products
            {last ? ` · imported ${localTime(last.taken_at, false)}` : ''}
            {portfolio.missing ? ` · ${portfolio.missing} missing from the latest delivery` : ''}
          </span>
        ) : (
          <span className="muted">No product list yet.</span>
        )}
        <span className="spacer" />
        {portfolio.products ? (
          <SortIntoFolders portfolioId={portfolio.id} onSay={setNotice} onError={fail} />
        ) : null}
        <button
          className={`btn sm ico-label${source ? '' : ' primary'}`}
          onClick={() => setImportFor({ sourceId: source?.id ?? null })}
          title={
            source ? 'Import the next delivery of this list and see what changed' : 'Import a product list'
          }
        >
          <ImportIcon /> {source ? 'Import update' : 'Import product list'}
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {portfolio.products ? (
        <ClassifyBar
          portfolioId={portfolio.id}
          counts={portfolio.classification}
          onConfirmAll={() => act(() => orch.confirm(portfolio.id, null))}
          onFinished={() => void refresh()}
        />
      ) : null}
      {portfolio.products ? (
        <PhotoBar portfolioId={portfolio.id} rev={rev} onFinished={() => setRev((r) => r + 1)} />
      ) : null}
      {notice ? (
        <div className="wb-note orch-outcome" onClick={() => setNotice(null)}>
          {notice}
        </div>
      ) : null}
      <RunStrip
        portfolioId={portfolio.id}
        rev={runRev}
        onChanged={() => {
          void reloadPage()
          review.reload()
        }}
        onOpenBoard={onOpenRuns}
        onNewRun={(ids) => void build.ask(ids)}
      />

      <div className="orch-body">
        <ProductTree
          nodes={tree.nodes}
          unplaced={tree.unplaced}
          total={portfolio.products}
          selected={node}
          onSelect={setNode}
          onCreate={async (parentId, name) =>
            act(() => orch.editTree(portfolio.id, { action: 'create', parent_id: parentId, name }))
          }
          onRename={async (nodeId, name) =>
            act(() => orch.editTree(portfolio.id, { action: 'rename', node_id: nodeId, name }))
          }
          onRemove={async (nodeId) => {
            setNode('all')
            act(() => orch.editTree(portfolio.id, { action: 'remove', node_id: nodeId }))
          }}
        />
        <div className="orch-list">
          <div className="orch-filters">
            <input
              className="orch-input"
              type="search"
              aria-label="Search products"
              placeholder="Search name, brand or key"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <select
              className="orch-select"
              aria-label="Classification state"
              value={state}
              onChange={(e) => setState(e.target.value as Classification | '')}
            >
              <option value="">Every state</option>
              {CLASSIFICATIONS.map((c) => (
                <option key={c} value={c}>
                  {STATE_LABEL[c]}
                </option>
              ))}
            </select>
            <label className="orch-toggle">
              <input
                type="checkbox"
                checked={missingOnly}
                onChange={(e) => setMissingOnly(e.target.checked)}
              />
              Missing only
            </label>
            <label
              className="orch-toggle"
              title="Products whose model was built as the pilot of its family: its followers learned from it, so it is the one to check first."
            >
              <input type="checkbox" checked={pilotsOnly} onChange={(e) => setPilotsOnly(e.target.checked)} />
              Pilots only
            </label>
            {portfolio.family_behind || behindOnly ? (
              <label
                className="orch-toggle"
                title="Products whose name or category changed since their family was set. Set another family, or select them and confirm it."
              >
                <input
                  type="checkbox"
                  checked={behindOnly}
                  onChange={(e) => setBehindOnly(e.target.checked)}
                />
                New name or category ({(portfolio.family_behind ?? 0).toLocaleString('en')})
              </label>
            ) : null}
          </div>
          {selected.size ? (
            <SelectionActions
              count={selected.size}
              nodes={tree.nodes}
              portfolioId={portfolio.id}
              onMove={(nodeId) => act(() => orch.move(portfolio.id, [...selected], nodeId))}
              onDecide={(family, decision) =>
                act(() => orch.decide(portfolio.id, [...selected], family, decision))
              }
              onConfirm={() => act(() => orch.confirm(portfolio.id, [...selected]))}
              onBuild={() => void build.ask([...selected])}
              buildBlocked={build.blocked}
              onClear={() => setSelected(new Set())}
            />
          ) : null}
          <ProductTable
            rows={rows}
            scores={review.scores.scores}
            total={total}
            offset={offset}
            limit={PAGE}
            selected={selected}
            openId={openId}
            loading={loading}
            onToggle={(id) =>
              setSelected((cur) => {
                const next = new Set(cur)
                if (!next.delete(id)) next.add(id)
                return next
              })
            }
            onToggleAll={(on) =>
              setSelected((cur) => {
                const next = new Set(cur)
                for (const r of rows) {
                  if (on) next.add(r.id)
                  else next.delete(r.id)
                }
                return next
              })
            }
            onOpen={setOpenId}
            onPage={(at) => void load(at)}
            onSelectMatching={() =>
              void orch
                .productIds(portfolio.id, filter)
                .then((res) => setSelected(new Set(res.ids)))
                .catch(fail)
            }
          />
        </div>
        {openId ? (
          <ProductDetail
            portfolioId={portfolio.id}
            productId={openId}
            rev={rev}
            scores={review.scores}
            onScoresChanged={() => {
              review.reload()
              void reloadPage()
            }}
            onClose={() => setOpenId(null)}
            onOpen={setOpenId}
          />
        ) : null}
      </div>

      <BuildDialog build={build} />
      {importFor ? (
        <ImportSheet
          portfolioId={portfolio.id}
          sourceId={importFor.sourceId}
          onClose={() => setImportFor(null)}
          onImported={() => {
            setImportFor(null)
            void refresh()
          }}
        />
      ) : null}
    </div>
  )
}
