/**
 * The profile check: one model pass over a portfolio's settings before a run, asking where they do not
 * fit together.
 *
 * A setting holds for every product, so a flaw in one comes back in every model of a run — as the same
 * review finding, which the builder of that model cannot act on. The reviewer of a model is therefore
 * told to keep such doubts apart (reviewFrame.ts); this is where they are raised once, to the person who
 * can change the setting, before anything was spent on it.
 *
 * The model judges; nothing here lists "known" conflicts. The reply is read into what the page can
 * show — a few points, each with the settings it is about and ways out — and a reply that is neither
 * points nor the word that there are none is no answer, never "the settings fit".
 *
 * Text a model reads, so English, and tested on a model before it changed — with a profile whose
 * settings do fit, where a point would be invented.
 */
import { collectText, type CostSample } from '../ai/stream'
import type { ProfileCheckPoint } from '../../shared/orchestration'
import type { TokenRange } from './pricing'
import { settingsOf } from './reviewFrame'
import type { Briefing, Profile } from './runRecords'

export const MAX_POINTS = 5
/** The whole reply when the settings fit. */
const NO_POINTS = 'NO POINTS'

export const SYSTEM_PROFILE_CHECK = [
  'You read the settings of a batch run before it starts. In the run an AI builds one life-cycle (LCA)',
  'model per product of a list, every model under these settings. Each model is then reviewed like an LCA',
  "study by a critical reviewer, who reads the settings as that study's goal and scope. Nobody can change",
  'a setting while the run works, and the builder of a model cannot change one at all: what the reviewer',
  'objects to in a setting, it objects to in every model, and nobody there can act on it.',
  '',
  'Say what that reviewer will hold against every model because of the settings alone: where they do not',
  'fit together, where one cannot be met with what the others allow, where the goal names a use that',
  'models built this way will not carry. The kind of thing meant, not a checklist: a goal that promises',
  'results fit for customers or for a comparison while the allowed sources and the review behind them',
  'cannot back that; a boundary that leaves out a stage the goal or the functional unit needs; an impact',
  'method that leaves out what matters for the kind of products the goal names; a rule for one stage',
  'applied to another; a fixed rule that contradicts a setting.',
  '',
  'Rules:',
  '- Only what the settings themselves cause. No general advice on doing LCA, nothing about a setting that',
  '  is merely unusual or could be more detailed, and nothing about a limit the goal itself states openly:',
  '  a study that says it stops at the factory gate is not at fault for leaving out the use of the product.',
  '- Each point names the settings it is about, by the label before the colon only; says in one or two sentences',
  '  what does not fit and what that does to the models; and gives one or two ways out, each a concrete',
  '  change to one setting.',
  `- At most ${MAX_POINTS} points, the gravest first. If the settings fit together, say so with the one line`,
  '  given below: an invented point costs the person a decision nobody needed.',
  '- Write in English.',
  '',
  'Reply in exactly this form, one block per point, with nothing before or after:',
  'POINT',
  'Settings: <label>; <label>',
  'Problem: <what does not fit, in one paragraph>',
  'Way out: <a change to one setting>',
  'Way out: <another, if there is one>',
  `If the settings fit together, reply with the single line: ${NO_POINTS}`
].join('\n')

/** The settings as the model reads them: what a model's reviewer is given, under the names the Profile
 *  page and the rules list show, so a point can say which field to change. */
export function profileCheckMessage(profile: Profile, rules: Briefing['rules']['rules'] = []): string {
  return [
    'The settings of the run:',
    ...settingsOf(profile, rules).map((x) => `- ${x.label}: ${x.value}`)
  ].join('\n')
}

const tidy = (text: string, max: number): string => text.replace(/\s+/g, ' ').trim().slice(0, max)
/** A line of the reply without the list or emphasis marks a model puts around it. */
const bare = (text: string): string => text.replace(/^[\s>*#-]+/, '').replace(/\*\*|__/g, '')
const FIELD = /^(settings?|problem|ways? out)\s*:\s*(.*)$/i

/**
 * The reply as points the page can show, or null when it is no answer at all. The form is lines, not
 * JSON: asked for a nested list, a model now and then dropped a key and with it the whole answer. A point
 * begins at its "Settings:" line (or at "POINT"), a field runs on until the next one, and only a reply
 * that holds a point with a problem, or the line that says there is none, counts as an answer — so prose
 * never reads as "the settings fit".
 */
export function pointsFrom(reply: string): ProfileCheckPoint[] | null {
  const points: ProfileCheckPoint[] = []
  /** Where a line without a field name belongs: the field before it runs on. */
  let into: 'problem' | 'way' | null = null
  /** Lines the reply holds beside code fences: "NO POINTS" is an answer only as the one line of it. */
  let said = 0
  let none = false
  const begin = (): ProfileCheckPoint => {
    const point: ProfileCheckPoint = { settings: [], problem: '', waysOut: [] }
    points.push(point)
    into = null
    return point
  }
  for (const raw of reply.split('\n')) {
    const text = bare(raw).trim()
    if (!text || text.startsWith('```')) continue
    said += 1
    if (/^no points\.?$/i.test(text)) {
      none = true
      continue
    }
    if (/^point\b[\s\d.:#-]*$/i.test(text)) {
      begin()
      continue
    }
    const open = points.at(-1)
    const field = FIELD.exec(text)
    if (!field) {
      if (open && into === 'problem') open.problem += ` ${text}`
      else if (open && into === 'way' && open.waysOut.length)
        open.waysOut[open.waysOut.length - 1] += ` ${text}`
      continue
    }
    const name = field[1].toLowerCase()
    if (name.startsWith('setting')) {
      const point = open && !open.settings.length && !open.problem ? open : begin()
      point.settings = field[2]
        .split(/[;·]/)
        .map((x) => x.trim())
        .filter(Boolean)
      into = null
    } else if (name === 'problem') {
      const point = open && !open.problem ? open : begin()
      point.problem = field[2]
      into = 'problem'
    } else if (open) {
      open.waysOut.push(field[2])
      into = 'way'
    }
  }
  const usable = points
    .filter((p) => p.problem.trim())
    .slice(0, MAX_POINTS)
    .map((p) => ({
      settings: p.settings.map((x) => tidy(x, 80)).slice(0, 6),
      problem: tidy(p.problem, 600),
      waysOut: p.waysOut
        .map((x) => tidy(x, 300))
        .filter(Boolean)
        .slice(0, 3)
    }))
  if (usable.length) return usable
  // "Nothing found" only when that is all the reply says: the word with a warning after it is no all-clear.
  return none && said === 1 ? [] : null
}

/** Requests one check may take: a reply that cannot be read is asked for once more. */
const ATTEMPTS = 2

/** Tokens one check takes, low to high: the input counted from the text that goes out (about four
 *  characters a token), the output from an empty list up to five full points written by a model that
 *  thinks before it answers. The high end holds the second request an unreadable reply costs. */
export function estimateCheckTokens(message: string): TokenRange {
  const input = Math.ceil((SYSTEM_PROFILE_CHECK.length + message.length) / 4)
  return {
    input: { low: input, high: input * ATTEMPTS },
    output: { low: 100, high: 3000 * ATTEMPTS }
  }
}

/**
 * The check: one pass through the model, and a second when the first reply cannot be read — a model now
 * and then drops a key from the list it was asked for, and the person would otherwise pay for a sentence
 * that says "check again". Throws on a provider error; null when neither reply was an answer.
 */
export async function checkProfile(
  profile: Profile,
  rules: Briefing['rules']['rules'],
  opts: { model: string; signal?: AbortSignal; onCost?: (model: string, sample: CostSample) => void }
): Promise<ProfileCheckPoint[] | null> {
  for (let attempt = 1; attempt <= ATTEMPTS; attempt += 1) {
    // A stream cut short — by the mode's switch, at the reply's ceiling, by a filter — hands back what it
    // had like a finished one; only the provider's own end signal tells them apart, and half a list is no
    // answer. Every adapter reports a reply that ended on its own as "stop".
    let finish = ''
    const reply = await collectText({
      model: opts.model,
      signal: opts.signal,
      onCost: opts.onCost,
      onFinish: (reason) => {
        finish = reason
      },
      messages: [
        { role: 'system', content: SYSTEM_PROFILE_CHECK },
        { role: 'user', content: profileCheckMessage(profile, rules) }
      ]
    })
    if (opts.signal?.aborted) return null
    const points = finish === 'stop' ? pointsFrom(reply) : null
    if (points) return points
  }
  return null
}
