import { useState } from 'react'

/**
 * A chapter's heading in the chapter list, edited in place.
 *
 * What is typed stays in the field until the author leaves it. The list around it is read again
 * whenever something else changes the report — a writer storing a chapter, an agent outside the app
 * adding or renaming one — and a title half typed must not be replaced by that. Leaving the field
 * stores the title only if the author changed it: a field merely clicked into would otherwise store
 * the heading it showed when it was entered, over a rename that arrived in between.
 */
export default function ChapterTitleField({
  title,
  placeholder,
  onCommit
}: {
  /** The stored title; empty while the chapter carries the standard heading of its kind. */
  title: string
  /** That standard heading. */
  placeholder: string
  /** Store the new title; resolves once the list shows what is stored — false if it could not be stored. */
  onCommit: (title: string) => Promise<boolean>
}): JSX.Element {
  /** What the author has typed and not yet stored; null while the field shows the stored title. */
  const [draft, setDraft] = useState<string | null>(null)
  const shown = draft ?? title
  return (
    <input
      className="rsec-title"
      value={shown}
      placeholder={placeholder}
      // The row is one line, so a long title ends in an ellipsis; the tooltip carries it whole.
      title={shown || placeholder}
      aria-label="Chapter title"
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        if (draft === null) return
        if (draft === title) return setDraft(null)
        // Shown until the list has been read again, so the old title does not flash back in between.
        // Typing that went on while the title was being stored stays, and so does a title that could
        // not be stored: leaving the field again stores what it then holds.
        const sent = draft
        void onCommit(sent).then(
          (stored) => setDraft((now) => (stored && now === sent ? null : now)),
          () => undefined
        )
      }}
    />
  )
}
