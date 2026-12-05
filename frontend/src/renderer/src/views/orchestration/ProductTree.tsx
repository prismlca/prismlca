/**
 * The portfolio's tree: categories from the list, families below them, and nodes people made. Clicking
 * a node filters the products to its subtree. A node can be renamed (the next import still finds it)
 * or removed once it is empty; new nodes go below the selected one.
 */
import { useMemo, useState } from 'react'

import { AddIcon, PencilIcon, TrashIcon } from '../../components/icons'
import type { TreeNode } from './api'

/** "all" = no filter, "none" = products without a place, otherwise a node id. */
export type NodeFilter = 'all' | 'none' | string

interface Props {
  nodes: TreeNode[]
  unplaced: number
  total: number
  selected: NodeFilter
  onSelect: (f: NodeFilter) => void
  onCreate: (parentId: string | null, name: string) => Promise<void>
  onRename: (nodeId: string, name: string) => Promise<void>
  onRemove: (nodeId: string) => Promise<void>
}

/** Products in a node and everything below it. */
export function subtreeCounts(nodes: TreeNode[]): Map<string, number> {
  const children = new Map<string | null, TreeNode[]>()
  for (const n of nodes) children.set(n.parent_id, [...(children.get(n.parent_id) ?? []), n])
  const out = new Map<string, number>()
  const count = (n: TreeNode): number => {
    const cached = out.get(n.id)
    if (cached !== undefined) return cached
    const sum = n.products + (children.get(n.id) ?? []).reduce((s, c) => s + count(c), 0)
    out.set(n.id, sum)
    return sum
  }
  nodes.forEach(count)
  return out
}

export default function ProductTree(p: Props): JSX.Element {
  const [editing, setEditing] = useState<{ id: string | null; parent: string | null; name: string } | null>(
    null
  )
  const counts = useMemo(() => subtreeCounts(p.nodes), [p.nodes])
  const children = useMemo(() => {
    const m = new Map<string | null, TreeNode[]>()
    for (const n of p.nodes) m.set(n.parent_id, [...(m.get(n.parent_id) ?? []), n])
    return m
  }, [p.nodes])
  const selectedNode = p.nodes.find((n) => n.id === p.selected) ?? null

  const save = async (): Promise<void> => {
    if (!editing) return
    const name = editing.name.trim()
    if (name) {
      if (editing.id) await p.onRename(editing.id, name)
      else await p.onCreate(editing.parent, name)
    }
    setEditing(null)
  }

  const input = (
    <input
      className="orch-input orch-tree-input"
      autoFocus
      aria-label="Node name"
      value={editing?.name ?? ''}
      maxLength={200}
      onChange={(e) => editing && setEditing({ ...editing, name: e.target.value })}
      onBlur={() => void save()}
      onKeyDown={(e) => {
        if (e.key === 'Enter') void save()
        if (e.key === 'Escape') setEditing(null)
      }}
    />
  )

  const row = (n: TreeNode, depth: number): JSX.Element => (
    <li key={n.id}>
      {editing?.id === n.id ? (
        <div className="orch-tree-row" style={{ paddingLeft: 8 + depth * 14 }}>
          {input}
        </div>
      ) : (
        <button
          className={`orch-tree-row${p.selected === n.id ? ' on' : ''}${n.family_key ? ' family' : ''}`}
          style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => p.onSelect(n.id)}
          onDoubleClick={() => setEditing({ id: n.id, parent: n.parent_id, name: n.name })}
          title={n.family_key ? `Product family “${n.family_key}”` : n.own ? 'A node you made' : undefined}
        >
          <span className="orch-tree-name">{n.name}</span>
          <span className="orch-tree-count">{counts.get(n.id) ?? 0}</span>
        </button>
      )}
      {(children.get(n.id) ?? []).length || editing?.parent === n.id ? (
        <ul>
          {(children.get(n.id) ?? []).map((c) => row(c, depth + 1))}
          {editing && !editing.id && editing.parent === n.id ? (
            <li className="orch-tree-row" style={{ paddingLeft: 8 + (depth + 1) * 14 }}>
              {input}
            </li>
          ) : null}
        </ul>
      ) : null}
    </li>
  )

  return (
    <div className="orch-tree">
      <div className="orch-tree-head">
        <span className="eyebrow">Tree</span>
        <span className="orch-tree-acts">
          <button
            className="act-icon"
            aria-label="New node"
            title={selectedNode ? `New node below “${selectedNode.name}”` : 'New node at the top'}
            onClick={() => setEditing({ id: null, parent: selectedNode?.id ?? null, name: '' })}
          >
            <AddIcon />
          </button>
          <button
            className="act-icon"
            aria-label="Rename node"
            title="Rename the selected node"
            disabled={!selectedNode}
            onClick={() =>
              selectedNode &&
              setEditing({ id: selectedNode.id, parent: selectedNode.parent_id, name: selectedNode.name })
            }
          >
            <PencilIcon />
          </button>
          <button
            className="act-icon danger"
            aria-label="Remove node"
            title={
              selectedNode && (counts.get(selectedNode.id) ?? 0) > 0
                ? 'Only an empty node can be removed: move its products first'
                : 'Remove the selected node'
            }
            disabled={!selectedNode || (counts.get(selectedNode.id) ?? 0) > 0}
            onClick={() => selectedNode && void p.onRemove(selectedNode.id)}
          >
            <TrashIcon />
          </button>
        </span>
      </div>
      <ul className="orch-tree-list" aria-label="Product tree">
        <li>
          <button
            className={`orch-tree-row${p.selected === 'all' ? ' on' : ''}`}
            onClick={() => p.onSelect('all')}
          >
            <span className="orch-tree-name">All products</span>
            <span className="orch-tree-count">{p.total}</span>
          </button>
        </li>
        {(children.get(null) ?? []).map((n) => row(n, 0))}
        {editing && !editing.id && editing.parent === null ? (
          <li className="orch-tree-row" style={{ paddingLeft: 8 }}>
            {input}
          </li>
        ) : null}
        {p.unplaced ? (
          <li>
            <button
              className={`orch-tree-row muted${p.selected === 'none' ? ' on' : ''}`}
              onClick={() => p.onSelect('none')}
            >
              <span className="orch-tree-name">Without a place</span>
              <span className="orch-tree-count">{p.unplaced}</span>
            </button>
          </li>
        ) : null}
      </ul>
    </div>
  )
}
