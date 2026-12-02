/**
 * The brief: everything the backend hands the writer of one chapter (`…/sections/{id}/brief`, or
 * `…/update-brief` for a chapter that is already written) — the assignment, the study, the numbers and
 * the placeholder paths that exist, and what the writer has to respect beyond them.
 */
import type { UpdateBrief } from './update'

export interface WriteBrief {
  kind?: string
  /** This chapter's writer may search the literature (engine/report_prompts.build_brief): the report
   *  allows it and the chapter is the introduction or the interpretation. */
  literature?: boolean
  /** The snapshot this brief's numbers come from, and the wording the chapter had. Both go back with
   *  every proposal: the gate refuses a write whose snapshot moved, the store one whose text did. */
  snapshot_id?: string
  text_version?: string
  /**
   * Stored study text → the text this document prints, for every string a translation moved. Used to
   * rewrite a LOOKUP answer before the model reads it: the snapshot is translated, the model is not,
   * and `get_process_details` answers out of the model — see `asPrinted` (V260).
   */
  printed_names?: Record<string, string>
  /**
   * Facts about THIS report's situation the writer must respect before writing — the ISO 14044
   * comparative-assertion guard, the weak-difference threshold, "one subject compares nothing". The
   * backend has always sent them; not forwarding them meant the writer produced exactly the sentences
   * the gate then flagged, and the flags are advisory — nothing but the author's eye caught them.
   */
  cautions?: string[]
  /** Named derivations the report can compute at typesetting time (sum, diff, percent, change, factor). */
  derivations?: string[]
  /** Chart sources a chapter may ask to have drawn, and the numeric fields allowed for each. */
  figure_sources?: Record<string, string[]>
  figure_kinds?: string[]
  /**
   * The label a chart asked for in this write will carry, so the paragraph can point at it. It depends on
   * what the chapter already draws, so it could not be guessed — and a guess that missed bought an
   * `unknown_reference` for the very chart the write had commissioned.
   */
  figure_ref?: string
  /**
   * What this chapter *already* shows — the tables and figures printed with it, each with the reference to
   * use. A comment chapter's assignment says "comment on the analysis below the table"; without this the
   * writer never learned what that table is, so it either ignored the figure beside it or described it.
   */
  renders?: { ref: string; kind: string; shows: string }[]
  title?: string
  language?: string
  prompt?: string
  /** The author's additional instructions for this chapter, also inside `prompt`; repeated last. */
  author_instructions?: string
  invariants?: string
  study?: Record<string, unknown>
  placeholders?: string[]
  /**
   * The other chapters, for the two whose job is to sum the document up. As STORED — placeholders
   * unresolved — so a summary copies `{{results.0.score}}` rather than the number it prints, which is
   * both what keeps it correct after a recompute and what gets it past the gate.
   */
  written?: Array<{ title: string; text: string }>
  /**
   * This report's chapters with one clause each, `this_one` on the writer's own, and where each
   * framing fact is settled. Seven of nine chapters are written blind and in parallel, so a writer
   * that does not know a Goal & Scope chapter exists has no choice but to define the functional unit
   * again — which it did, five times over (V256).
   */
  document_plan?: {
    chapters?: Array<Record<string, string>>
    settled_elsewhere?: Record<string, string>
    /** Which chapter tells each finding in full (phase shares, the scenario spread, data quality). */
    told_elsewhere?: Record<string, string>
  }
  /**
   * The server's own selection of snapshot values for the writer (`report_prompts.brief_facts`).
   * Preferred over the local selection below: it lives beside the prompts and the gate, so the
   * three cannot drift — the local one had, and the writer was being told to read fields
   * (`checks`, `trade_offs`, the process notes) it was never handed.
   */
  facts?: Record<string, unknown>
  data?: Record<string, unknown>
  /** What the author answered when a writer asked — part of the study record from then on. */
  author_answers?: Array<{ question: string; answer: string }>
  /**
   * Present on an update brief (`…/update-brief`): the chapter as it stands and what changed under
   * it. The writer then answers with replacements, not with a new chapter (writer/update.ts).
   */
  update?: UpdateBrief
}
