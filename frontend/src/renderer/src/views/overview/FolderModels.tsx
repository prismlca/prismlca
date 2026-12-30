import { FolderIcon } from '../../components/icons'
import type { DatabaseInfo } from '../../lib/api'
import { useStepwise } from '../../lib/useStepwise'
import ModelCard, { type ModelCardActions } from './ModelCard'

/** Cards laid out per step. A workspace may hold a thousand models in one folder, and a card is a dozen
 *  nodes: all of them at once took the page seconds to open, for a list whose top is what anybody reads. */
const MODEL_STEP = 60

/** The models of one open folder, as cards, `MODEL_STEP` at a time (lib/useStepwise): more are added as
 *  the list is scrolled towards its end. A new search starts again at the top. */
export default function FolderModels({
  under,
  models,
  snippets,
  dragging,
  query,
  actions
}: {
  /** The folder's name, repeated above its models where subfolders stand between them and its heading. */
  under?: string
  models: DatabaseInfo[]
  snippets: Record<string, string>
  /** The model being dragged, if any. */
  dragging: string | null
  query: string
  actions: ModelCardActions
}): JSX.Element {
  const [shown, sentinel] = useStepwise(MODEL_STEP, query)
  return (
    <div className={`ov-folder-b${under ? ' named' : ''}`}>
      {under ? (
        <div className="ov-folder-under">
          <FolderIcon />
          <span>{under}</span>
        </div>
      ) : null}
      {models.length === 0 ? <div className="ov-folder-empty">Drag a model here.</div> : null}
      {models.slice(0, shown).map((m) => (
        <ModelCard
          key={m.name}
          model={m}
          snippet={snippets[m.name]}
          dragging={dragging === m.name}
          actions={actions}
        />
      ))}
      {shown < models.length ? <div ref={sentinel} className="ov-folder-more" aria-hidden="true" /> : null}
    </div>
  )
}
