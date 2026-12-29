import { useEffect, useState } from 'react'
import { api, type DatabaseInfo } from '../lib/api'
import {
  AddIcon,
  CompassIcon,
  DatabaseIcon,
  ExternalLinkIcon,
  FlaskIcon,
  FlowIcon,
  FolderIcon,
  ImportIcon,
  ModelIcon,
  PackageIcon,
  SearchIcon,
  UserIcon
} from '../components/icons'
import ModelInfo from '../components/ModelInfo'
import { ExportBundleSheet, ImportBundleSheet } from './BundleDialogs'
import ImportWizard from './ImportWizard'
import whatsNew from '../assets/whats-new.json'
import githubLogo from '../assets/logos/github.svg'
import linkedinLogo from '../assets/logos/linkedin.svg'
import { GITHUB_URL, HANDBOOK_URL, LINKEDIN_URL, openLink } from '../lib/links'
import LicenceLink from './overview/LicenceLink'
import PrivacyLink from './overview/PrivacyLink'
import UpdatesLink from './overview/UpdatesLink'
import { restartWelcomeTour } from '../welcome/restartTour'
import ConfirmDialog, { type ConfirmSpec } from './ConfirmDialog'
import { fmtInt } from '../lib/format'
import LastModelsCard from './overview/LastModelsCard'
import ModelList from './overview/ModelList'
import NewsCard from './overview/NewsCard'
import { useStepwise } from '../lib/useStepwise'
import { useStudySnippets } from './overview/useStudySnippets'

/** Entries of assets/whats-new.json — newest first. Every shipped FEATURE (not bugfixes) gets a
 * new entry there; the sidebar shows the FULL history (the list grows forever, panel scrolls) —
 * `NEWS_STEP` at a time, the next ones added as the reader scrolls near the end. */
const NEWS_STEP = 30
interface FeatureEntry {
  date: string
  title: string
  details?: string
}

/**
 * The Overview page: model list (left, fixed width), a splash-styled dashboard card with the
 * project's key numbers (centre), and the latest features (right).
 */
export default function Overview({
  project,
  databases,
  methodsCount,
  onOpenModel,
  onImportedModel,
  onImportedDatabase,
  onRenamedModel,
  onModelInfoClosed,
  onNewModel,
  onDuplicateModel,
  onDeleteModel,
  onCheckUpdates
}: {
  /** The active Brightway project — "Last models" is kept per project. */
  project: string
  databases: DatabaseInfo[]
  methodsCount: number
  onOpenModel: (name: string) => void
  /** A model that did not exist a moment ago: the list has to be re-fetched before opening it, or the
   *  model dropdown and this list both still describe the world from before the import. */
  onImportedModel: (name: string) => void
  /** An import landed in the library. The list has to be re-fetched (the search panel offers the
   *  library as a target), but the user stays here: the library is not a study to open. */
  onImportedDatabase: () => void
  /** Renamed in its info sheet: the list, the model dropdown and the open model all still say the old
   *  name, and every request under it would 404. */
  onRenamedModel: (from: string, to: string) => void
  /** The info sheet closed. What it wrote — study fields, comparison links, the reference quantity — went
   *  through the command bus, so Undo and the audit log have to be re-read, as the Model page does. */
  onModelInfoClosed: () => void
  onNewModel: () => void
  onDuplicateModel: (name: string) => void
  onDeleteModel: (name: string) => void
  /** Opens Settings → About, where the update check runs. */
  onCheckUpdates: () => void
}): JSX.Element {
  const models = databases.filter((d) => d.kind === 'foreground')
  const backgrounds = databases.filter((d) => d.kind === 'background')
  // The user's own library. One number on the overview, because "did my import land?" should not
  // need the model page to answer.
  const libraryCount = databases.filter((d) => d.kind === 'library').reduce((sum, d) => sum + d.node_count, 0)
  const elementaryFlows = databases
    .filter((d) => d.kind === 'biosphere')
    .reduce((sum, d) => sum + d.node_count, 0)

  const [query, setQuery] = useState('')
  const [version, setVersion] = useState<string | null>(null)
  const [infoFor, setInfoFor] = useState<string | null>(null) // Model-info dialog target
  const [exportFor, setExportFor] = useState<string | null>(null) // model whose bundle to write
  const [importingDatabase, setImportingDatabase] = useState(false)
  const [importing, setImporting] = useState(false)
  const [snippetRev, setSnippetRev] = useState(0) // bumped after edits so snippets reload

  // Goal & scope per model, one request for all of them.
  // JSON round-trip, NOT join/split on a separator — model names may contain any character.
  const modelKey = JSON.stringify(models.map((m) => m.name))
  const snippets = useStudySnippets(modelKey, snippetRev)

  useEffect(() => {
    let alive = true
    void api<{ app_version: string }>('GET', '/api/v1/system/info')
      .then((info) => {
        if (alive) setVersion(info.app_version)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  const news = whatsNew as FeatureEntry[]
  // The whole list was laid out on every visit to this page: 241 entries, 964 nodes, 61 ms — four
  // frames — for a panel whose top few entries are what anybody reads (measured). Thirty first, thirty
  // more whenever the end comes into view (lib/useStepwise).
  const [newsShown, newsMore] = useStepwise(NEWS_STEP)

  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)

  return (
    <div className="work">
      <aside className="panel">
        <div className="panel-h eyebrow">Models</div>
        <div className="ov-toolrow">
          <div className="search ov-search">
            <SearchIcon />
            <input placeholder="Find a model…" value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
          {/* One a row, then two sharing one: the order is how often each is pressed, and the
              widths say so without a word. */}
          <button
            className="btn ico-label ov-wide"
            onClick={onNewModel}
            title="Create another model, or duplicate an existing one"
          >
            <AddIcon /> Model
          </button>
          {/* Two ways of taking something in, side by side because that is the choice being made:
              a PrismLCA model of your own, or processes from other software. Neither label says
              "import" — the import glyph on both says it once, and the label is then free to say
              what arrives. */}
          <button
            className="btn ico-label"
            onClick={() => setImporting(true)}
            title="Import a model from a .prism file or from the spreadsheet PrismLCA exports"
          >
            <ImportIcon /> Model
          </button>
          <button
            className="btn ico-label"
            onClick={() => setImportingDatabase(true)}
            title="Import processes from SimaPro, openLCA, GaBi, EcoSpold or ILCD into your library"
          >
            <ImportIcon /> Processes
          </button>
        </div>
        <ModelList
          models={models}
          query={query}
          snippets={snippets}
          cards={{
            onOpen: onOpenModel,
            onInfo: setInfoFor,
            onDuplicate: onDuplicateModel,
            onExport: setExportFor,
            onDelete: onDeleteModel
          }}
          ask={setConfirm}
        />
      </aside>

      <div className="stage ov-stage">
        <div className="ov-home">
          {/* The greeting, the two doors out of the app, and the way back into the tour. No card
              around it: the stage carries the prism facets itself (assets/overview-bg.webp), and a
              bordered panel on top of a picture only fights it (design decision). */}
          <header className="ov-hero">
            <div className="ov-prism" />
            <h1>
              Prism<b>LCA</b>
            </h1>
            <div className="ov-tagline">
              Life Cycle Assessment, <b>Simplified.</b>
            </div>
            <p className="ov-lede">
              Build, explore and communicate credible life cycle assessments, with an assistant that knows
              your model.
            </p>
            <div className="ov-cta">
              {/* Both of these leave PrismLCA, and the same arrow-out-of-a-pane says so on both. The
                  handbook is the green one because it is the answer to nearly every first question;
                  GitHub is where the code and the issue tracker are. */}
              <button
                className="btn primary ico-label"
                onClick={() => openLink(HANDBOOK_URL)}
                title="Open the handbook in your browser"
              >
                <ExternalLinkIcon /> Handbook
              </button>
              <button
                className="btn ico-label"
                onClick={() => openLink(GITHUB_URL)}
                title="Open the source repository on GitHub"
              >
                <img className="ov-cta-logo" src={githubLogo} alt="" /> GitHub
              </button>
              {/* The tour is shown once and never again — this is the only way back to it. Clearing
                  the flag is all it takes; the tour's own gate does the rest. It used to be a link in
                  the footer, where nobody looking for it would think to look. */}
              <button
                className="btn ico-label ov-cta-quiet"
                onClick={restartWelcomeTour}
                title="Run the first-start tour again"
              >
                <CompassIcon /> Take the tour again
              </button>
            </div>
          </header>

          {/* What this installation holds, in one line. The background databases keep their names
              underneath the number: "2" alone answers a question nobody asks. */}
          <div className="ov-stats">
            <div className="ov-stat">
              <ModelIcon />
              <div className="ov-stat-num">{fmtInt(models.length)}</div>
              <div className="ov-stat-label">Models</div>
            </div>
            {/* Which ones, and how big, on hover: the column is a hundred-odd pixels wide and a
                database name is longer than that, so a visible list only wrapped into rubble. */}
            <div
              className="ov-stat"
              title={backgrounds.map((d) => `${d.name} · ${fmtInt(d.node_count)} datasets`).join('\n')}
            >
              <DatabaseIcon />
              <div className="ov-stat-num">{fmtInt(backgrounds.length)}</div>
              <div className="ov-stat-label">Background databases</div>
            </div>
            <div className="ov-stat">
              <FolderIcon />
              <div className="ov-stat-num">{fmtInt(libraryCount)}</div>
              <div className="ov-stat-label">My processes</div>
            </div>
            <div className="ov-stat">
              <FlowIcon />
              <div className="ov-stat-num">{fmtInt(elementaryFlows)}</div>
              <div className="ov-stat-label">Elementary flows</div>
            </div>
            <div className="ov-stat">
              <FlaskIcon />
              <div className="ov-stat-num">{fmtInt(methodsCount)}</div>
              <div className="ov-stat-label">LCIA indicators</div>
            </div>
          </div>

          {/* Under the numbers: the way back into recent work, and what is new around the project. */}
          <div className="ov-cards">
            <LastModelsCard project={project} databases={databases} onOpenModel={onOpenModel} />
            <NewsCard />
          </div>

          {/* All at the right edge, a middle dot apart. */}
          <div className="ov-meta">
            <span>
              <PackageIcon /> Version {version ?? '—'}
            </span>
            <span className="ov-meta-sep" aria-hidden="true" />
            <UpdatesLink onOpen={onCheckUpdates} />
            <span className="ov-meta-sep" aria-hidden="true" />
            <LicenceLink />
            <span className="ov-meta-sep" aria-hidden="true" />
            <PrivacyLink />
            <span className="ov-meta-sep" aria-hidden="true" />
            <span className="ov-meta-dev">
              <UserIcon /> Lead developer:
              <button
                className="ov-meta-link"
                onClick={() => openLink(LINKEDIN_URL)}
                title="Jonas Harth on LinkedIn"
              >
                Jonas Harth
                <img src={linkedinLogo} alt="" />
              </button>
            </span>
          </div>
        </div>
      </div>

      <aside className="panel right">
        <div className="panel-h eyebrow">What&rsquo;s new</div>
        <div className="panel-b ov-news">
          {news.slice(0, newsShown).map((n) => (
            <div key={`${n.date}:${n.title}`} className="ov-news-item">
              <div className="ov-news-date">{n.date}</div>
              <div className="ov-news-title">{n.title}</div>
              {n.details ? <div className="ov-news-details">{n.details}</div> : null}
            </div>
          ))}
          {newsShown < news.length ? (
            <div ref={newsMore} className="ov-news-more" aria-hidden="true" />
          ) : null}
        </div>
      </aside>

      {infoFor ? (
        <ModelInfo
          database={infoFor}
          onRenamed={(next) => {
            onRenamedModel(infoFor, next)
            setInfoFor(next) // the sheet stays open on the same model, under its new name
          }}
          onClose={() => {
            setInfoFor(null)
            setSnippetRev((r) => r + 1) // an edited goal/scope should show in the list right away
            onModelInfoClosed()
          }}
        />
      ) : null}
      {confirm ? <ConfirmDialog spec={confirm} onClose={() => setConfirm(null)} /> : null}
      {exportFor ? <ExportBundleSheet database={exportFor} onClose={() => setExportFor(null)} /> : null}
      {importingDatabase ? (
        <ImportWizard onClose={() => setImportingDatabase(false)} onDone={() => onImportedDatabase()} />
      ) : null}
      {importing ? (
        <ImportBundleSheet
          onClose={() => setImporting(false)}
          onImported={(name, renamed) => {
            setImporting(false)
            // A rename has to be said out loud, not just done: without this the import of a model you
            // already have looks like it did nothing, or worse, like it overwrote the original. The
            // model opens on OK — opening first could unmount this view and swallow the notice.
            if (renamed) {
              // Two truths, two sentences: a name PrismLCA chose over the one asked for, and a stand-in the
              // user accepted because the bundle's own name was taken. A name the user typed needs no
              // notice at all (V340).
              setConfirm({
                title:
                  renamed === 'deviated' ? 'Imported under a new name' : 'Imported beside the existing model',
                message:
                  renamed === 'deviated'
                    ? `Imported as "${name}" — the name you asked for was not available.`
                    : `Imported as "${name}".\n\nA model of the bundle's original name already existed and was left ` +
                      `untouched — the two are separate models.`,
                notice: true,
                onConfirm: () => onImportedModel(name)
              })
              return
            }
            // Straight into it — through the path that refreshes the database list first. Calling
            // `onOpenModel` here left the list and the dropdown describing the world from before the
            // import, so the model only showed up after restarting the app.
            onImportedModel(name)
          }}
        />
      ) : null}
    </div>
  )
}
