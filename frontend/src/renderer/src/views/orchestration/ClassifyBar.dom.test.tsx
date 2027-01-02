import { act, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { setAS } from '../../lib/appSettings'
import ClassifyBar from './ClassifyBar'

it('names the model of the provider chosen in Settings while the page stays open', async () => {
  let modelLabel = 'Model A (Provider A)'
  const estimateClassify = vi.fn(async () => ({ products: 2, model: 'm', modelLabel, usd: null }))
  const set = vi.fn(async () => {
    modelLabel = 'Model B (Provider B)'
    return null
  })
  ;(window as unknown as { prism: unknown }).prism = {
    appSettings: { set },
    orchestration: { estimateClassify }
  }
  render(
    <ClassifyBar
      portfolioId="p1"
      counts={{ pending: 2, proposed: 0, confirmed: 0, unclassifiable: 0 }}
      onConfirmAll={vi.fn()}
      onFinished={vi.fn()}
    />
  )
  expect(await screen.findByRole('button', { name: /Model A \(Provider A\)/ })).toBeTruthy()
  act(() => setAS({ provider: 'anthropic' }))
  expect(await screen.findByRole('button', { name: /Model B \(Provider B\)/ })).toBeTruthy()
})
