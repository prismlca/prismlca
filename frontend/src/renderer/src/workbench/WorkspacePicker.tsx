/**
 * The workspace switcher and its actions: new, back up, restore, delete. Two parts, so that the sidebar can
 * right-align the actions in the title row (the row of the dropdown is too narrow) while the wider setup gate
 * keeps them in one line. The gate needs them too: an empty workspace, which hides the sidebar, can still be
 * left or deleted.
 */
import { ImportIcon, SaveIcon, TrashIcon } from '../components/icons'

export interface WorkspacePickerProps {
  project: string
  projects: string[]
  onSwitch: (name: string) => void
  onNew: () => void
  onBackup: () => void
  onRestore: () => void
  onDelete: (name: string) => void
}

export function WorkspaceSelect({
  project,
  projects,
  onSwitch
}: Pick<WorkspacePickerProps, 'project' | 'projects' | 'onSwitch'>): JSX.Element {
  return (
    <select
      className="proj-sel"
      value={project}
      onChange={(e) => onSwitch(e.target.value)}
      title="Switch workspace — one background database and the models built on it (a Brightway project on disk)"
    >
      {(projects.length ? projects : [project]).map((p) => (
        <option key={p} value={p}>
          {p}
        </option>
      ))}
    </select>
  )
}

export function WorkspaceActions({
  project,
  onNew,
  onBackup,
  onRestore,
  onDelete
}: Omit<WorkspacePickerProps, 'projects' | 'onSwitch'>): JSX.Element {
  return (
    <div className="scen-card-actions">
      <button
        className="act-icon"
        onClick={onNew}
        aria-label="New workspace"
        title="Create a new workspace — with background data copied from another one, or empty to import into"
        style={{ fontSize: 14, lineHeight: 1 }}
      >
        ＋
      </button>
      {/* A backup is the third thing people mean by "export" and the one that must not be sent to
          anyone: it holds the ecoinvent copy. So it asks first, with the licence sentence the backend
          supplies — one string, three places. */}
      <button
        className="act-icon"
        onClick={onBackup}
        aria-label="Back up this workspace"
        title="Write a full backup of this workspace to disk (for yourself — it contains licensed data)"
      >
        <SaveIcon />
      </button>
      <button
        className="act-icon"
        onClick={onRestore}
        aria-label="Restore a workspace backup"
        title="Restore a workspace backup (.tar.gz) as a workspace of its own — nothing existing is replaced"
      >
        <ImportIcon />
      </button>
      <button
        className="act-icon danger"
        onClick={() => onDelete(project)}
        disabled={project === 'default'}
        aria-label="Delete workspace"
        title="Delete the selected workspace and all its data (via Brightway)"
      >
        <TrashIcon />
      </button>
    </div>
  )
}
