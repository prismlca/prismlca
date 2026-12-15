/**
 * The bracketed note the app puts in front of every user turn of the chat — the study language, today's
 * date and the name of the active model, plus the title instruction in a new chat — and keeping the
 * model's copies of it out of the reply.
 *
 * It rides on the USER turn, not in the system prompt (V418): the study language (unset in turn 1, "de"
 * by turn 2 of every build) and the new-chat title instruction were the two lines that made the system
 * block of turn 2 differ from turn 1 — and a changed system block invalidates the entire cached prefix,
 * so the first follow-up question of a long chat paid the whole context uncached (0.82 $ / 263k tokens,
 * twice measured). Here it sits behind the cached prefix and costs a few tokens. Today's date rides
 * here too: no model knows it, and one guessed a study date three months back. The renderer shows only
 * what the user typed.
 *
 * The active model's name rides here for the same reason, between chats instead of between turns: named
 * in the system prompt, it made that block a different one for every model, so no two chats shared the
 * cached prefix. A batch that builds fifty models paid the tool definitions and the prompt fifty times in
 * full, and so does anyone who moves from one model's chat to the next within minutes.
 *
 * Some models open their reply with a copy of the note anyway — GPT-6 Luna in nearly every answer, even
 * an updated one (`[Study language: English]` after it had recorded the language under a turn that
 * said none was recorded), Hy4 now and then. The prompt says the note is no part of a reply;
 * `noteEcho` is the guard for the models that copy it regardless.
 */
import { localDate } from './localTime'
import { LANGUAGE_NAMES } from './systemPrompt'

/** The line of the note that names the active model. The name stands as it is — a tool takes it letter for
 *  letter, and two models may differ in a space — except that a run of control characters, which no typed
 *  name can hold, becomes one space: the note is read line by line. */
export function activeModelLine(activeDb: string | null | undefined): string {
  const name = (activeDb ?? '').replace(/ *[\u0000-\u001f\u007f]+ */g, ' ')
  return name.trim() ? `[Active model: ${name}]` : '[No model is open]'
}

/** The note for one user turn. `today` is a parameter for the tests only. */
export function turnNote(
  activeDb: string | null | undefined,
  studyLanguage: string | undefined,
  isNewChat: boolean,
  today = localDate()
): string {
  const langName = studyLanguage ? (LANGUAGE_NAMES[studyLanguage] ?? studyLanguage) : undefined
  return [
    langName ? `[Study language: ${langName}]` : '[No study language recorded yet]',
    `[Today: ${today}]`,
    activeModelLine(activeDb),
    isNewChat
      ? 'This is a NEW chat: your first action must be to call `set_chat_title` with a short, punchy title (3–6 words) for the conversation. Do not mention the title to the user.'
      : ''
  ]
    .filter(Boolean)
    .join('\n')
}

/** One line of the note in the form the app writes it — the only text the guard ever drops. A copy that
 *  names a language the app never wrote is dropped too: the line is ours either way. */
const NOTE_LINE =
  /^\[(?:Study language: [^\]\n]{1,40}|No study language recorded yet|Today: [^\]\n]{1,40}|No model is open)\]$/
const NOTE_OPENINGS = [
  '[Study language: ',
  '[No study language recorded yet]',
  '[Today: ',
  '[No model is open]'
]
/** The note has three such lines. A fourth one in a row is no copy but a model stuck on the line: it
 *  passes, so the loop's repetition cut-off sees it instead of a stream that grows nowhere until its limit. */
const MAX_DROPPED = 3

/**
 * Whether `line` is a copy of a note line. The line that names the model is matched letter for letter
 * against the one this turn carried (`modelLine`), never by a pattern: a name may hold brackets, and a
 * pattern loose enough for that would also take a sentence of the answer that happens to open with the
 * label and end on a bracket.
 */
const isNote = (line: string, modelLine: string | undefined): boolean =>
  NOTE_LINE.test(line) || (!!modelLine && line === modelLine)

/** Whether a line that has not ended yet may still turn out to be a note line. */
function mayBecomeNote(line: string, modelLine: string | undefined): boolean {
  if (isNote(line, modelLine)) return true // complete, but its line break has not arrived yet
  if (modelLine?.startsWith(line)) return true
  if (line.length > 60) return false
  return NOTE_OPENINGS.some((o) => o.startsWith(line) || (line.startsWith(o) && !line.includes(']')))
}

export interface NoteEcho {
  /** What of `delta` may be shown now: '' while the opening of the round is still undecided. */
  pass(delta: string): string
  /** At the end of the stream: what is still held back, unless it was only a copy of the note. */
  end(): string
  /** How many copied note lines were dropped. */
  readonly dropped: number
}

/**
 * The guard for one round of streamed text. It holds back the opening of the round until that is
 * either a copy of a note line — dropped, with the blank lines after it — or plainly something else,
 * which then passes unchanged. Only the opening: the copies seen so far all stood there (after the
 * questions-and-answers block the app inserts, or after the text of an earlier round), and a line
 * further down may be the model quoting the note on purpose. Text that starts with a bracket for its own
 * reasons (`[1]`, a Markdown link) is released at the first character that no note line has.
 *
 * @param modelLine the line of this turn's note that names the active model (`activeModelLine`).
 */
export function noteEcho(modelLine?: string): NoteEcho {
  let held = ''
  let open = false
  let dropped = 0
  return {
    get dropped() {
      return dropped
    },
    pass(delta) {
      if (open) return delta
      held += delta
      for (;;) {
        const rest = held.trimStart()
        const br = rest.indexOf('\n')
        const line = (br < 0 ? rest : rest.slice(0, br)).trimEnd()
        const guarding = dropped < MAX_DROPPED
        if (guarding && br >= 0 && isNote(line, modelLine)) {
          held = rest.slice(br + 1)
          dropped++
          continue
        }
        if (br < 0 && (!rest || (guarding && mayBecomeNote(rest, modelLine)))) return ''
        open = true
        // After a dropped copy the reply starts at its first word, not at the blank lines that
        // separated it from the note.
        const out = dropped ? rest : held
        held = ''
        return out
      }
    },
    end() {
      if (open) return ''
      open = true
      const all = held
      held = ''
      if (dropped < MAX_DROPPED && isNote(all.trim(), modelLine)) {
        dropped++
        return ''
      }
      return dropped ? all.trimStart() : all
    }
  }
}
