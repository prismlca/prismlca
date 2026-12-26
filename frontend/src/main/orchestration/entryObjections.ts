/**
 * What a pilot's reviewer said against the knowledge entries the pilot wrote, from the review to the pilot's finish.
 * The review asks for it apart from the model (reviewKnowledge.ts); the pilot corrects the entry or says why it
 * stays. What stands is recorded as soon as the review answers, and again with the reasons at the finish; the entry
 * shows it to a person, and a later attempt of the pilot takes it up again (backend entry_objections.py).
 *
 * It never stops a pilot: a finish that leaves an objection without an answer is asked about it once, and the next
 * one goes through, the objection on record without a reason. Whatever cannot be read counts as settled.
 *
 * One per attempt. Text a model reads, so English, and tested on a model before it changed.
 */
import type { ReviewAside } from '../ai/unattended'
import { tasks } from './runRecords'
import type { Transport } from './coreCalls'
import { splitReview, writtenEntries } from './reviewKnowledge'

export interface Objection {
  id: string
  /** The version the reviewer read. */
  version: number
  /** The setting it breaks, by its short name. */
  setting: string
  /** The entry's words the reviewer quotes. */
  words: string
  /** Why the pilot left the entry; empty until it said so. */
  reason: string
}

const MAX_WORDS = 2000
const said = (o: Objection): string => `- ${o.id} (v${o.version}) breaks "${o.setting}": "${o.words}"`

export class EntryObjections {
  private readonly raised = new Map<string, Objection>()
  private asked = false
  private resumed = false
  /** A list with an objection is on record, so an empty one has something to take back. */
  private recorded = false

  /** `tags`: what each tag of the reviewer's list of settings names (reviewFrame.ts). */
  constructor(
    private readonly api: Transport,
    private readonly of: { taskId: string; attemptId: string },
    private readonly tags: Readonly<Record<string, string>>
  ) {}

  /** The reviewer's second question: the entries this pilot wrote, as they stand at the review. */
  async aside(): Promise<ReviewAside | null> {
    const entries = await this.entries()
    if (!entries.length) return null
    const versions = new Map(entries.map((e) => [String(e.id), Number(e.version)]))
    return {
      section: writtenEntries(entries),
      take: async (text, cut) => {
        const { review, reviewDone, entries: broken, answered } = splitReview(text)
        const now = broken.flatMap((b): Objection[] => {
          const version = versions.get(b.id)
          const setting = this.tags[b.tag]
          return version && setting
            ? [{ id: b.id, version, setting, words: b.words.slice(0, MAX_WORDS), reason: '' }]
            : [] // an entry the pilot did not write, or a setting the run does not have
        })
        // The last review of a version decides about it, once it answered in full: one that never came to the
        // entries, or stopped among them, clears none. An objection to an earlier version stays on record.
        if (answered && !cut)
          for (const [id, version] of versions)
            if (this.raised.get(id)?.version === version) this.raised.delete(id)
        for (const o of now) this.raised.set(o.id, o)
        await this.save()
        return { review, reviewDone, ...(now.length ? { answer: objectionsAnswer(now) } : {}) }
      }
    }
  }

  /** What a finish is answered instead of being recorded: the objections neither corrected nor given a reason.
   *  Null when there is none, and after it has asked once. */
  async unanswered(kept: unknown): Promise<string | null> {
    if (this.asked) return null
    const now = await this.entries().catch(() => null)
    if (!now) return null
    const reasons = reasonsOf(kept)
    const open = [...this.raised.values()].filter(
      (o) =>
        !o.reason && !reasons.get(o.id) && now.some((e) => e.id === o.id && Number(e.version) === o.version)
    )
    if (!open.length) return null
    this.asked = true
    return (
      'Not finished yet. The reviewer says these knowledge entries of yours break a setting of the run, and each ' +
      `still stands as it was:\n${open.map(said).join('\n')}\n` +
      'Other products are told to follow them. Correct each with knowledge_replace so that it follows the setting; ' +
      'where the reviewer is wrong, leave the entry. Then call finish again, with kept_entries: [{id, reason}] ' +
      'for each one you left. Your model needs no new review for this unless you change the model.'
    )
  }

  /** The pilot's reasons for the entries it left, on record with the objections. */
  async settle(kept: unknown): Promise<void> {
    const reasons = reasonsOf(kept)
    for (const o of this.raised.values()) o.reason = reasons.get(o.id) ?? o.reason
    await this.save()
  }

  /** The pilot's entries as they stand; the first read also takes up what an earlier attempt left open. */
  private async entries(): Promise<Array<Record<string, unknown>>> {
    const entries = await tasks.writtenKnowledge(this.api, this.of.taskId)
    if (!this.resumed)
      for (const e of entries) {
        const o = e.objection as (Omit<Objection, 'id'> & { open: boolean }) | undefined
        const id = String(e.id)
        if (o)
          this.raised.set(id, {
            id,
            version: o.version,
            setting: o.setting,
            words: o.words,
            reason: o.reason ?? ''
          })
      }
    this.resumed = true
    this.recorded ||= this.raised.size > 0
    return entries
  }

  /** On record at once: the attempt may end before its finish. Losing the record never costs the review. */
  private async save(): Promise<void> {
    if (!this.raised.size && !this.recorded) return
    this.recorded = true
    await tasks.recordObjections(this.api, this.of.attemptId, [...this.raised.values()]).catch(() => null)
  }
}

/** What the pilot reads beside its review. */
export function objectionsAnswer(objections: readonly Objection[]): string {
  return (
    'This is not about your model and none of the findings above. The reviewer also read the knowledge entries you ' +
    `wrote, and says these break a setting of the run:\n${objections.map(said).join('\n')}\n` +
    'Other products are told to follow them, now. Check each against the setting: if the reviewer is right, ' +
    'correct the entry with orchestration action knowledge_replace so that it follows the setting; if not, leave it ' +
    'and give your reason in finish, kept_entries: [{id, reason}]. Record no resolution for them. Correcting an ' +
    'entry does not change your model, so it needs no new review; whether your model breaks the same setting is ' +
    'for the findings above.'
  )
}

function reasonsOf(kept: unknown): Map<string, string> {
  const out = new Map<string, string>()
  for (const k of Array.isArray(kept) ? kept : []) {
    const { id, reason } = (k ?? {}) as { id?: unknown; reason?: unknown }
    if (typeof id === 'string' && typeof reason === 'string' && reason.trim())
      out.set(id.trim().toUpperCase(), reason.trim().slice(0, 1000))
  }
  return out
}
