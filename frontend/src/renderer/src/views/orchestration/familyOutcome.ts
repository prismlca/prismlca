/** The line the review queue says once a person has answered a report that products belong to another family. */

interface Answered {
  answered: string[]
  family: string
  /** Each waiting task's outcome: "cancelled" when its run cannot build it in the new family. */
  tasks: Array<{ to: string }>
}

const products = (n: number): string => `${n} product${n === 1 ? '' : 's'}`

/** What moving did: a task its run cannot build in the new family (no pilot released there, or the task had
 *  ended) waits for a new run. */
export function movedLine(id: string, res: Answered): string {
  const later = res.tasks.filter((t) => t.to === 'cancelled').length
  const moved = `${id}: ${products(res.answered.length)} moved to “${res.family}”.`
  if (!later) return moved
  const which = later === res.tasks.length ? (later === 1 ? 'It is' : 'They are') : `${later} of them are`
  const them = later === 1 ? 'it' : 'them'
  return `${moved} ${which} not built in this run: a new run with ${them} builds ${them} in “${res.family}”.`
}

export const keptLine = (id: string, res: Answered): string =>
  `${id}: ${products(res.answered.length)} kept in “${res.family}”.`
