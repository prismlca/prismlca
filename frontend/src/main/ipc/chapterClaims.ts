/**
 * Which report chapters somebody is working on right now: one run per chapter, decided in main.
 *
 * Every way of starting a writer arrives here — the plan's Run, the update an answer starts on its own,
 * a single Write, a second window. The renderer's own "is a run under way" is a render behind, so two of
 * them can fire before either has painted; and each call gets its own abort controller and cost
 * account, so nothing else stops two paid runs on one chapter, the second text then lost to the
 * text-version check at the store.
 */
const busy = new Set<string>()

/** A chapter's key: its section route, which both writer calls know. */
export const chapterKey = (base: string, sectionId: string): string => `${base}/sections/${sectionId}`

/** Take these chapters for one run, or refuse the whole run if any is taken. Returns the release. */
export function claimChapters(keys: string[]): () => void {
  if (keys.some((k) => busy.has(k)))
    throw new Error(
      'A writer is already working on this chapter — wait for that run to finish, then start this one again.'
    )
  const mine = [...new Set(keys)]
  mine.forEach((k) => busy.add(k))
  return () => mine.forEach((k) => busy.delete(k))
}

/** Whether a run holds this chapter right now. */
export const isClaimed = (key: string): boolean => busy.has(key)

/**
 * The chapter each window has open in its chapter editor, by window. The author's typing lives in that
 * editor until it is saved, where no store check can see it — so a change arriving from outside the
 * app (an external agent's edit) is refused for a chapter that is open, instead of landing under the
 * author's hands.
 */
const open = new Map<number, string>()

/** A window opened a chapter in its editor (`key`) or closed it (null). */
export function setEditing(windowId: number, key: string | null): void {
  if (key) open.set(windowId, key)
  else open.delete(windowId)
}

/** Whether a window has this chapter open in its editor. */
export const isEditing = (key: string): boolean => [...open.values()].includes(key)

/** The section route a claim is filed under, from the report's parts — what `reportBase` builds in the renderer. */
export const chapterRoute = (database: string, reportId: string, sectionId: string): string =>
  chapterKey(`/api/v1/report/one/${encodeURIComponent(database)}/${encodeURIComponent(reportId)}`, sectionId)
