/**
 * What one attempt has read of the knowledge base: every entry its briefing listed, and every entry an answer of
 * the `orchestration` tool put in front of the model since — a search, a refusal, a claim that is settled, the
 * entry it wrote or corrected — each at the versions it read. A worker's write and correction send this list, and
 * the backend refuses them while their scope holds an entry the attempt has not read at its current version
 * (orchestration/knowledge.py, `_unread`).
 *
 * Read means the whole entry reached the model, so three things do not count:
 * - an answer's entries before the model's next reply: the calls of one reply all run before the model reads
 *   any of their answers, so a second write in the same reply has not read what the first one's refusal named
 *   (`ToolCtx.round`, set by the agent loop);
 * - the answers of a round the loop dropped before the model read them, to fit the context (`ToolCtx.unreadRounds`);
 * - an answer longer than the part of a tool answer that always reaches the model whole (resultBudget.ts): a
 *   longer one may be cut;
 * - a mention without the statement — an id in a precedent's list, an applied id, a topic.
 *
 * Kept here, not in the backend: only the main process sees what stood in the model's text, a search is a read
 * that records nothing, and the briefing is read before its attempt exists. The model cannot set the list; it is
 * not part of the tool's schema. One list per attempt: the tool is built for one, and a retry starts again from
 * its own briefing. Its publish records the list with the model (orchestration/knowledge_seen.py), as it stood when
 * the attempt finished; an attempt published after a restart has lost it, and what it read stays open for its model.
 */
import { RESULT_BASE_CHARS } from '../ai/resultBudget'

export interface ShownEntry {
  id: string
  version: number
}

export class KnowledgeShown {
  /** Per entry, each version read and the round whose answer brought it. */
  private readonly heardAt = new Map<string, Array<{ version: number; round: number }>>()
  /** Rounds whose answers never reached the model. */
  private readonly lost = new Set<number>()
  /** The round of the attempt's finish: what came in that round's answers the model never read. */
  private finishRound: number | undefined

  /** `briefed`: the entries the briefing listed, read before the first round. */
  constructor(briefed: ReadonlyArray<unknown> = []) {
    this.briefed(briefed)
  }

  /** More entries the briefing listed, read before the first round. */
  briefed(entries: ReadonlyArray<unknown>): void {
    this.note(entries, -Infinity)
  }

  /** The rounds whose answers the loop dropped before the model read them (`ToolCtx.unreadRounds`, the run's
   *  whole list), taken at every call. */
  dropped(rounds: readonly number[] | undefined): void {
    for (const r of rounds ?? []) this.lost.add(r)
  }

  /** An answer of the tool given in `round`, as it goes to the model. Without a round (outside the chat's
   *  loop), each call counts as a round of its own. */
  heard(answer: string, round: number | undefined): void {
    if (answer.length > RESULT_BASE_CHARS) return
    let out: unknown
    try {
      out = JSON.parse(answer)
    } catch {
      return // a sentence, not entries
    }
    if (!out || typeof out !== 'object') return
    const o = out as { entries?: unknown; entry?: unknown }
    this.note(Array.isArray(o.entries) ? o.entries : [], round ?? -Infinity)
    this.note([o.entry], round ?? -Infinity)
  }

  /** What the model has read when it makes a call in `round`: each entry at the highest version an earlier
   *  round's answer, or the briefing, showed it. */
  read(round: number | undefined): ShownEntry[] {
    const before = round ?? Infinity
    const out: ShownEntry[] = []
    for (const [id, heard] of this.heardAt) {
      const versions = heard.filter((h) => h.round < before && !this.lost.has(h.round)).map((h) => h.version)
      if (versions.length) out.push({ id, version: Math.max(...versions) })
    }
    return out
  }

  /** The attempt finished in `round`. */
  finished(round: number | undefined): void {
    this.finishRound = round
  }

  /** What the attempt had read when it finished: what its publish records. */
  atFinish(): ShownEntry[] {
    return this.read(this.finishRound)
  }

  private note(entries: ReadonlyArray<unknown>, round: number): void {
    for (const e of entries) {
      if (!e || typeof e !== 'object') continue
      const { id, version, statement } = e as { id?: unknown; version?: unknown; statement?: unknown }
      const v = Number(version)
      if (typeof id !== 'string' || typeof statement !== 'string' || !Number.isInteger(v) || v < 1) continue
      const heard = this.heardAt.get(id) ?? []
      heard.push({ version: v, round })
      this.heardAt.set(id, heard)
    }
  }
}
