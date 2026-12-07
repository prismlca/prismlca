/**
 * The profile tab's data: the current revision and the draft being edited, writing a revision (asking first
 * when it would make models outdated), and the lists its pickers offer (background databases, method
 * families, the active provider's models).
 */
import { useEffect, useState } from 'react'

import { aiModels, type AiModelInfo } from '../../lib/ai'
import { api, type DatabaseInfo } from '../../lib/api'
import type { ConfirmSpec } from '../ConfirmDialog'
import { orch, type ProfileBody, type ProfileState } from './api'
import { outdateQuestion } from './outdateQuestion'

export interface MethodFamily {
  family: string
  methods: { method: string[]; name: string }[]
}

export function useProfile(portfolioId: string): {
  state: ProfileState | null
  draft: ProfileBody | null
  setDraft: (b: ProfileBody) => void
  /** Write the draft, or `next` in its place, as the next revision (none when nothing changed). */
  apply: (next?: ProfileBody) => Promise<void>
  backgrounds: string[]
  families: MethodFamily[]
  models: AiModelInfo[]
  error: string | null
  clearError: () => void
  /** Asked before a change makes models outdated (outdateQuestion.ts); shown by the page. */
  question: ConfirmSpec | null
  clearQuestion: () => void
} {
  const [state, setState] = useState<ProfileState | null>(null)
  const [draft, setDraft] = useState<ProfileBody | null>(null)
  const [backgrounds, setBackgrounds] = useState<string[]>([])
  const [families, setFamilies] = useState<MethodFamily[]>([])
  const [models, setModels] = useState<AiModelInfo[]>([])
  const [error, setError] = useState<string | null>(null)
  const [question, setQuestion] = useState<ConfirmSpec | null>(null)
  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))

  useEffect(() => {
    let live = true
    orch
      .profile(portfolioId)
      .then((s) => {
        if (!live) return
        setState(s)
        setDraft(s.body)
      })
      .catch(fail)
    void api<DatabaseInfo[]>('GET', '/api/v1/databases')
      .then((dbs) => live && setBackgrounds(dbs.filter((d) => d.kind === 'background').map((d) => d.name)))
      .catch(() => undefined)
    void api<{ families: MethodFamily[] }>('GET', '/api/v1/lcia/families')
      .then((r) => live && setFamilies(r.families))
      .catch(() => undefined)
    void aiModels()
      .then((m) => live && setModels(m))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [portfolioId])

  const write = async (body: ProfileBody, confirm: boolean): Promise<void> => {
    await orch.writeProfile(portfolioId, body, confirm)
    setError(null)
    setState(await orch.profile(portfolioId))
  }

  const apply = async (next?: ProfileBody): Promise<void> => {
    const body = next ?? draft
    if (!body) return
    if (next) setDraft(next)
    try {
      await write(body, false)
    } catch (e) {
      // A change that leaves models behind waits for the person's answer; Cancel puts the stored profile back.
      const ask = outdateQuestion(
        e,
        () => void write(body, true).catch(fail),
        () => state && setDraft(state.body)
      )
      if (ask) setQuestion(ask)
      else fail(e)
    }
  }

  return {
    state,
    draft,
    setDraft,
    apply,
    backgrounds,
    families,
    models,
    error,
    clearError: () => setError(null),
    question,
    clearQuestion: () => setQuestion(null)
  }
}
