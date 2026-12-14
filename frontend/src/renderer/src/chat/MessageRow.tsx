import { memo, useMemo, useRef, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import type { PluggableList } from 'unified'
import remarkGfm from 'remark-gfm'
import type { AttachmentMeta, ChatMessage } from '../lib/ai'
import { safeMarkdownUrl } from '../lib/markdownUrl'
import { ArrowUpRightIcon, FolderIcon, PaperclipIcon } from '../components/icons'
import { ToolTraceList } from './ToolTraceList'
import { attachExtent } from './chatFormat'
import { splitAskTranscript } from './askTranscript'
import { AnsweredQuestions } from './AnsweredQuestions'
import { AnswerSources } from './WebSources'
import { ChatChart } from './ChatChart'
import { WorkerBrief } from './WorkerBrief'
import { parseWorkerBrief } from '../../../shared/workerBrief'
import { chartBlockCount, remarkChartBlocks } from './remarkChartBlocks'

/**
 * One finished message of the transcript.
 *
 * Lifted out of `messages.map` and memoised (11.09.2026). Every render of the panel used to rebuild
 * the whole conversation — and with it re-parse every message's Markdown, see `Markdown` below. The
 * panel renders for reasons that have nothing to do with the history: a tool label arriving, the
 * bottom-of-transcript flag flipping as you scroll, the Workbench above re-rendering. None of those
 * change a message that was written ten minutes ago.
 *
 * This only works because every `setMessages` call appends with `[...m, next]`, so the objects of
 * older messages keep their identity. A future call that rebuilds the array element by element would
 * silently switch this memo off again — if you touch `setMessages`, keep the spread.
 */
export const MessageRow = memo(function MessageRow({
  m,
  labels,
  onJump,
  onReveal
}: {
  m: ChatMessage
  labels: Record<string, string>
  onJump: (code: string) => void
  onReveal: (a: AttachmentMeta, inFolder: boolean) => void
}): JSX.Element {
  return (
    <div className={`chat-msg ${m.role}`}>
      {m.tools?.length ? (
        <ToolTraceList
          traces={m.tools}
          labels={labels}
          summary
          cost={m.cost}
          researchCost={m.research_cost}
          provider={m.provider}
        />
      ) : null}
      {m.role === 'assistant' ? (
        <AssistantText text={m.content} onJump={onJump} />
      ) : (
        <UserText text={m.content} />
      )}
      {/* The pages the provider's web search found and the answer cites — read from the stored trace. */}
      {m.role === 'assistant' ? <AnswerSources traces={m.tools} /> : null}
      {/* The reason a run failed, as stored with its answer: the message the window showed at the time
          is gone after a reload, and "why did this not work yesterday" was unanswerable. */}
      {m.role === 'assistant' && m.error ? <div className="chat-error">Error: {m.error}</div> : null}
      {/* The files that travelled with this turn. They are content parts beside the prose, so they
          leave no trace in `content` — without this row a reloaded chat looks as if nothing had been
          attached at all. */}
      {m.attachments?.length ? (
        <div className="chat-attach-list sent">
          {m.attachments.map((a, j) => (
            <span key={a.id || `${a.name}-${j}`} className="chat-attach sent">
              <button
                className="chat-attach-open"
                title={`Open ${a.name} (${attachExtent(a)}) from the workspace's sources`}
                onClick={() => onReveal(a, false)}
              >
                <PaperclipIcon />
                <span className="chat-attach-name">{a.name}</span>
                <span className="chat-attach-note">{attachExtent(a)}</span>
              </button>
              <button
                className="chat-attach-x"
                title="Show this file in the workspace's sources folder"
                onClick={() => onReveal(a, true)}
              >
                <FolderIcon />
              </button>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  )
})

/** A user's message as typed — or, in a batch worker's chat, the assignment the run gave it, by sections. */
function UserText({ text }: { text: string }): JSX.Element {
  const brief = useMemo(() => parseWorkerBrief(text), [text])
  return brief ? <WorkerBrief brief={brief} /> : <>{text}</>
}

/**
 * An assistant's text: Markdown, with the questions it asked and the user's answers drawn as such
 * rather than as the quoted lines they are stored as (chat/askTranscript.ts). `live` marks the answer
 * that is still streaming in, where a chart block may not be finished yet.
 */
export function AssistantText({
  text,
  onJump,
  live = false
}: {
  text: string
  onJump: (code: string) => void
  live?: boolean
}): JSX.Element {
  const segments = useMemo(() => splitAskTranscript(text), [text])
  // Where each piece's charts start among the answer's: the chart budget is per answer, and every
  // Markdown piece numbers its own blocks from 0. One piece, the usual case, needs no count, and the
  // last piece never does — no offset comes after it. A streaming answer publishes up to once a frame,
  // so a finished piece is counted once and its count kept for as long as its text stays the same.
  const counted = useRef(new Map<string, number>())
  const chartOffsets = useMemo(() => {
    if (segments.length < 2) return [0]
    const kept = new Map<string, number>()
    let n = 0
    const offsets = segments.map((s, i) => {
      const at = n
      if (s.kind === 'text' && i < segments.length - 1) {
        const c = counted.current.get(s.text) ?? chartBlockCount(s.text)
        kept.set(s.text, c)
        n += c
      }
      return at
    })
    counted.current = kept
    return offsets
  }, [segments])
  return (
    <>
      {segments.map((s, i) =>
        s.kind === 'text' ? (
          <Markdown key={i} text={s.text} onJump={onJump} live={live} chartOffset={chartOffsets[i] ?? 0} />
        ) : (
          <AnsweredQuestions key={i} pairs={s.pairs} />
        )
      )}
    </>
  )
}

/** Module-level, so the array identity never changes. It used to be a literal in the JSX below,
 *  which handed `ReactMarkdown` a new array on every single render. */
const REMARK_PLUGINS: PluggableList = [remarkGfm, [remarkChartBlocks, { live: false }]]
const REMARK_PLUGINS_LIVE: PluggableList = [remarkGfm, [remarkChartBlocks, { live: true }]]

/**
 * Let our own `prism:process/<code>` links through, and filter everything else with `safeMarkdownUrl`.
 *
 * Without the exemption the jump-to-canvas links never work: `defaultUrlTransform` allows only
 * http(s), irc(s), mailto and xmpp and returns '' for anything else, so every `prism:` link would reach
 * the `a` component below with an EMPTY href — the `startsWith('prism:process/')` branch would be dead
 * code, and the model's process references would render as ordinary links that do nothing when
 * clicked. Nothing on screen would say so, because a link that does nothing looks exactly like a link
 * you have not clicked yet.
 *
 * Only this one prefix is exempted, and it ends in a span that calls `jumpToProcess` — the filter is
 * there to stop `javascript:` URLs, and it still does.
 */
const urlTransform = (url: string): string => (url.startsWith('prism:process/') ? url : safeMarkdownUrl(url))

/**
 * The process name with the arrow glued to its last word, so the arrow never opens a line on its own.
 * Only a plain-text name can be cut; one with markup inside (code, emphasis) keeps its children whole
 * and the arrow simply follows.
 */
function withTrailingArrow(children: ReactNode): ReactNode {
  const text =
    typeof children === 'string'
      ? children
      : Array.isArray(children) && children.length === 1 && typeof children[0] === 'string'
        ? children[0]
        : null
  if (text === null)
    return (
      <>
        {children}
        <span className="chat-proclink-tail">
          <ArrowUpRightIcon />
        </span>
      </>
    )
  const cut = text.lastIndexOf(' ', text.trimEnd().length - 1) + 1
  return (
    <>
      {text.slice(0, cut)}
      <span className="chat-proclink-tail">
        {text.slice(cut)}
        <ArrowUpRightIcon />
      </span>
    </>
  )
}

/** The hast element under a `pre`, as far as `pre` below reads it. */
interface HastCode {
  type?: string
  tagName?: string
  properties?: { className?: unknown; dataOpenFence?: unknown; dataChartIndex?: unknown }
  children?: { type?: string; value?: string }[]
}

/**
 * The code of an `echarts` block, or null for any other `pre`. The text is read from the hast node
 * rather than from the rendered children, which react-markdown may already have turned into elements.
 */
function echartsSource(
  node: { children?: unknown[] } | undefined
): { source: string; open: boolean; index: number } | null {
  // Only a block the plugin numbered is a chart: one it did not see has no place in the budget.
  const code = node?.children?.[0] as HastCode | undefined
  if (code?.type !== 'element' || code.tagName !== 'code') return null
  const cls = code.properties?.className
  if (!Array.isArray(cls) || !cls.includes('language-echarts')) return null
  const source = (code.children ?? []).map((c) => (c.type === 'text' ? (c.value ?? '') : '')).join('')
  const index = code.properties?.dataChartIndex
  if (typeof index !== 'number') return null
  return { source: source.trim(), open: code.properties?.dataOpenFence === true, index }
}

/**
 * Render assistant Markdown; `prism:process/<code>` links become clickable jumps to the canvas, and an
 * `echarts` code block becomes the chart it describes (ChatChart.tsx).
 *
 * Memoised, and that is not a micro-optimisation: react-markdown 10 has NO cache. Its body is
 * `createProcessor(options)` → `parse` → `runSync` → build React elements, all synchronous, on every
 * invocation (node_modules/react-markdown/lib/index.js:175). Un-memoised, one render of the panel
 * re-parsed the Markdown of every message in the conversation — forty messages meant forty full
 * parser runs, and the frame that landed in is the hitch a reader feels while scrolling
 * (11.09.2026). `text` is a string and `onJump` is stable (see `jump` in CanvasChat), so the default
 * shallow compare is all this needs.
 */
export const Markdown = memo(function Markdown({
  text,
  onJump,
  live = false,
  chartOffset = 0
}: {
  text: string
  onJump: (code: string) => void
  live?: boolean
  /** How many chart blocks the answer holds before this piece of it (see `AssistantText`). */
  chartOffset?: number
}): JSX.Element {
  // Rebuilt only when the handler, `live` or the offset changes, i.e. never for a stored message — a fresh map here
  // would defeat the memo above by handing ReactMarkdown new component functions on every render, and
  // with them unmount and redraw every chart.
  const components = useMemo(
    () => ({
      // While the answer streams, a chart block without its closing fence is a placeholder, not
      // half a JSON text that grows line by line and then turns into a chart.
      pre: ({ node, children }: { node?: { children?: unknown[] }; children?: ReactNode }) => {
        const chart = echartsSource(node)
        if (!chart) return <pre>{children}</pre>
        return (
          <ChatChart source={chart.source} pending={live && chart.open} index={chartOffset + chart.index} />
        )
      },
      a: ({ href, children }: { href?: string; children?: ReactNode }) => {
        const h = href ?? ''
        if (h.startsWith('prism:process/')) {
          // Guarded, because the text being decoded is written by a MODEL. `decodeURIComponent`
          // throws URIError on a broken escape ('%E9' is not valid UTF-8), and there is no error
          // boundary around the panel — one such link in an answer would take the whole workbench
          // down, and again on every reopen, because chats are persisted and replayed. Until
          // 11.09.2026 this branch was unreachable (see `urlTransform` above), which is why the hole
          // had never opened. A name we cannot read is shown as the plain words the model wrote:
          // nothing to click, and the rest of the answer still readable.
          let code: string | null = null
          try {
            code = decodeURIComponent(h.slice('prism:process/'.length))
          } catch {
            code = null
          }
          if (code === null) return <>{children}</>
          const target = code
          // A span with the button role rather than a <button> (which lays out as an inline block, so
          // a long name could not wrap) or an <a href> (whose middle-click asks Electron for a new
          // window). Enter and Space are a button's keys, so they are wired by hand.
          return (
            <span
              className="chat-proclink"
              role="button"
              tabIndex={0}
              title="Show this process on the canvas"
              onClick={() => onJump(target)}
              onKeyDown={(e) => {
                if (e.key !== 'Enter' && e.key !== ' ') return
                e.preventDefault()
                onJump(target)
              }}
            >
              {withTrailingArrow(children)}
            </span>
          )
        }
        return (
          <a
            href={h}
            onClick={(e) => {
              e.preventDefault()
              if (/^https?:\/\//.test(h)) void window.prism.openExternal(h)
            }}
          >
            {children}
          </a>
        )
      }
    }),
    [onJump, live, chartOffset]
  )
  return (
    <ReactMarkdown
      remarkPlugins={live ? REMARK_PLUGINS_LIVE : REMARK_PLUGINS}
      components={components}
      urlTransform={urlTransform}
    >
      {text}
    </ReactMarkdown>
  )
})
