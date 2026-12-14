/**
 * A batch worker's assignment as a person reads it in the worker's chat. The main process writes it as the turn's
 * user message (main/orchestration/briefing.ts): a few lines of introduction, then sections each opened and closed
 * by a tag on a line of its own (`<product id="…">` … `</product>`), the last one always `<done_when>`. Its first
 * sentence and that structure tell an assignment from a message a person typed — a message with anything else
 * (another start, a section left open) is shown as written, so nothing a person sent is hidden or reworded.
 */

export interface BriefSection {
  /** "Done when", "Product", "Fixed rules" … — the tag in words; empty for text that stood between sections. */
  title: string
  /** What the tag's attributes say that a person can use (a family path, a skill's name); ids are left out. */
  note: string
  /** The section's text with its line breaks; a tag inside it (a skill in the fixed rules) became a heading line. */
  body: string
}

export interface WorkerBrief {
  intro: string
  sections: BriefSection[]
}

/** How an assignment begins: a batch run's, a work order's (main/orchestration/briefing.ts `briefingText`). */
const OPENINGS = [
  'You are building the life-cycle model of ONE product as part of an orchestrated batch:',
  'You are changing the existing life-cycle model of ONE product for a work order:'
]

const OPEN = /^<([a-z_]+)((?:\s+[a-z_]+="[^"]*")*)\s*>$/
const CLOSE = /^<\/([a-z_]+)>$/
const ATTR = /([a-z_]+)="([^"]*)"/g
/** Attributes of the assignment that only identify or count (a product's id and revision, a profile's revision, an
 *  attempt's number): the heading leaves them out and keeps a family's path, a skill's name, a model's. */
const IDENTIFYING = new Set(['id', 'rev', 'revision', 'n'])

const words = (tag: string): string => {
  const s = tag.replace(/_/g, ' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

function note(attrs: string): string {
  const values = [...attrs.matchAll(ATTR)]
    .filter((m) => !IDENTIFYING.has(m[1]))
    .map((m) => m[2].trim())
    .filter(Boolean)
  return values.join(' · ')
}

/** The assignment's parts, or null when `text` is not one: another first sentence, a section left open, or no
 *  `<done_when>` section last. */
export function parseWorkerBrief(text: string): WorkerBrief | null {
  if (!OPENINGS.some((o) => text.startsWith(o))) return null
  const lines = text.split('\n')
  const intro: string[] = []
  const sections: BriefSection[] = []
  let open: { tag: string; title: string; note: string; body: string[] } | null = null
  for (const raw of lines) {
    const line = raw.trim()
    const opened = OPEN.exec(line)
    const closed = CLOSE.exec(line)
    if (!open && opened) {
      open = { tag: opened[1], title: words(opened[1]), note: note(opened[2] ?? ''), body: [] }
    } else if (open && closed && closed[1] === open.tag) {
      sections.push({ title: open.title, note: open.note, body: open.body.join('\n').trim() })
      open = null
    } else if (open) {
      // A tag inside a section (a skill inside the fixed rules) becomes a heading line; its closing tag goes.
      if (closed) continue
      const inner = opened
        ? `${words(opened[1])}${note(opened[2] ?? '') ? `: ${note(opened[2] ?? '')}` : ''}`
        : null
      open.body.push(inner ?? raw)
    } else if (!sections.length) {
      intro.push(raw)
    } else if (line) {
      // Text between sections stays where it stood, untitled.
      const last = sections[sections.length - 1]
      if (last.title) sections.push({ title: '', note: '', body: line })
      else last.body += `\n${line}`
    }
  }
  if (open || sections.at(-1)?.title !== 'Done when') return null
  return { intro: intro.join('\n').trim(), sections }
}
