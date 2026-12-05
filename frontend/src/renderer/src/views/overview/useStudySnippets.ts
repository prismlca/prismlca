import { useEffect, useState } from 'react'
import { api } from '../../lib/api'
import { nameMap } from '../../lib/nameMap'

/** Model name → its goal and scope as one line, for the overview's cards. One request for the whole
 *  workspace (`/study/snippets`): one per model queued a thousand requests behind each other before the
 *  last card had its text. Read again whenever `models` (the names, as one string) or `rev` changes —
 *  `rev` is bumped after an edit that may have changed a study. Model names may contain any character,
 *  so the map has no prototype (lib/nameMap). */
export function useStudySnippets(models: string, rev: number): Record<string, string> {
  const [snippets, setSnippets] = useState<Record<string, string>>(nameMap)
  useEffect(() => {
    let alive = true
    void api<{ models: Record<string, { goal?: string; scope?: string }> }>('GET', '/api/v1/study/snippets')
      .then(({ models: studies }) => {
        const pairs = Object.entries(studies).map(
          ([name, s]) => [name, [s.goal, s.scope].filter(Boolean).join(' — ')] as const
        )
        if (alive) setSnippets(nameMap(pairs))
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [models, rev])
  return snippets
}
