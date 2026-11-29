import type { ReactNode } from 'react'
import type { NoteBlock, NoteSpan, ReleaseNotes as Notes, VersionNotes } from '../../../../shared/updates'
import { openLink, releasePage, RELEASES_URL } from '../../lib/links'

/**
 * What is new since the installed version, under "What is new …" on the About page: the notes of the version
 * found and of the ones in between, newest first. Main has read them from the release feed into blocks
 * (main/releaseNotes.ts); this builds the elements, so the feed's HTML never reaches the window. The page's h4
 * is its sticky section head, so one version's notes have h5 headings; with several versions each has an h5
 * of its own and the headings inside its notes move down to h6. Several versions end with the releases page,
 * because the feed may not reach back to the installed one. Links open in the browser like every other link
 * in the app.
 */
export function ReleaseNotes({ notes }: { notes: Notes }): JSX.Element {
  const several = notes.versions.length > 1
  return (
    <div className="release-notes">
      {several ? (
        notes.versions.map((v) => (
          <section key={v.version} className="release-notes-version" aria-label={`Version ${v.version}`}>
            <h5>Version {v.version}</h5>
            <Version notes={v} heading="h6" />
          </section>
        ))
      ) : (
        <Version notes={notes.versions[0]} heading="h5" />
      )}
      {several ? (
        <p className="release-notes-cut">
          Notes of earlier versions are on the{' '}
          <button type="button" className="link-btn" onClick={() => openLink(RELEASES_URL)}>
            releases page
          </button>
          .
        </p>
      ) : null}
    </div>
  )
}

type Heading = 'h5' | 'h6'

function Version({ notes, heading }: { notes: VersionNotes; heading: Heading }): JSX.Element {
  return (
    <>
      <Blocks blocks={notes.blocks} heading={heading} />
      {notes.cut ? (
        <p className="release-notes-cut">
          Shortened here — the full notes are on the{' '}
          <button type="button" className="link-btn" onClick={() => openLink(releasePage(notes.version))}>
            release page
          </button>
          .
        </p>
      ) : null}
    </>
  )
}

function Blocks({ blocks, heading }: { blocks: NoteBlock[]; heading: Heading }): JSX.Element {
  return (
    <>
      {blocks.map((b, i) => (
        <Block key={i} block={b} heading={heading} />
      ))}
    </>
  )
}

function Block({ block, heading: H }: { block: NoteBlock; heading: Heading }): JSX.Element {
  if (block.kind === 'heading')
    return (
      <H>
        <Spans spans={block.spans} />
      </H>
    )
  if (block.kind === 'paragraph')
    return (
      <p>
        <Spans spans={block.spans} />
      </p>
    )
  if (block.kind === 'code')
    return (
      <pre>
        <code>{block.text}</code>
      </pre>
    )
  const items = block.items.map((item, i) => (
    <li key={i}>
      <Blocks blocks={item} heading={H} />
    </li>
  ))
  return block.ordered ? <ol>{items}</ol> : <ul>{items}</ul>
}

function Spans({ spans }: { spans: NoteSpan[] }): JSX.Element {
  return (
    <>
      {spans.map((s, i) => (
        <Span key={i} span={s} />
      ))}
    </>
  )
}

function Span({ span }: { span: NoteSpan }): JSX.Element {
  let el: ReactNode = span.text
  if (span.code) el = <code>{el}</code>
  if (span.em) el = <em>{el}</em>
  if (span.strong) el = <strong>{el}</strong>
  const href = span.href
  if (href)
    el = (
      <button type="button" className="link-btn" title={`Open ${href}`} onClick={() => openLink(href)}>
        {el}
      </button>
    )
  return <>{el}</>
}
