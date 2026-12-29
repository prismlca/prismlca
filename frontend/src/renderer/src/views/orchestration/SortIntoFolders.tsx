/**
 * "Sort into folders": the portfolio's models go into folders of the Overview's model list that follow the product
 * tree. A run files the models it creates there itself; this is for the ones from before, and for what changed in
 * the tree since. It says first what it would change, and asks.
 */
import { useState } from 'react'

import { FolderIcon } from '../../components/icons'
import { reloadFolders } from '../../lib/modelFolders'
import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import { orch } from './api'
import { nothingToSort, sortQuestion, sortedText } from './sortText'

interface Props {
  portfolioId: string
  onSay: (text: string) => void
  onError: (e: unknown) => void
}

export default function SortIntoFolders({ portfolioId, onSay, onError }: Props): JSX.Element {
  const [question, setQuestion] = useState<ConfirmSpec | null>(null)
  const [busy, setBusy] = useState(false)

  const during = async (fn: () => Promise<void>): Promise<void> => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      onError(e)
    } finally {
      setBusy(false)
    }
  }

  const sort = (): Promise<void> =>
    during(async () => {
      const done = await orch.sortIntoFolders(portfolioId)
      onSay(sortedText(done))
      await reloadFolders()
    })

  const ask = (): Promise<void> =>
    during(async () => {
      const plan = await orch.sortPreview(portfolioId)
      const nothing = nothingToSort(plan)
      if (nothing) onSay(nothing)
      else setQuestion({ ...sortQuestion(plan), onConfirm: () => void sort() })
    })

  return (
    <>
      <button
        className="btn sm ico-label"
        disabled={busy}
        onClick={() => void ask()}
        title="Sort the portfolio’s models on the Overview into folders that follow the product tree"
      >
        <FolderIcon /> Sort into folders
      </button>
      {question ? <ConfirmDialog spec={question} onClose={() => setQuestion(null)} /> : null}
    </>
  )
}
