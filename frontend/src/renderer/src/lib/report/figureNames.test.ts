import { describe, expect, it, vi } from 'vitest'

// Every chart "draws" as its whole option, so the words on its axes can be read back as text.
vi.mock('../charts/reportFigures', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../charts/reportFigures')>()),
  chartSvg: (option: unknown) => `<svg>${JSON.stringify(option)}</svg>`
}))
vi.mock('../../views/PalettePicker', () => ({
  paletteColors: async () => ({ accent: '#000000', deep: '#000000', paper: '#ffffff' })
}))

import { figuresFromSnapshot, type SourcesSnapshot } from './figures'

const PATHS = [
  'EF v3.1 / climate change / gwp',
  'EF v3.1 / acidification / ae',
  'EF v3.1 / land use / sqp',
  'EF v3.1 / water use / udp'
]

function snapshot(indicators?: Record<string, string>): SourcesSnapshot {
  const scores = (shift: number) => PATHS.map((p, i) => ({ method_label: p, score: i + 1 + shift }))
  return {
    data: {
      results: PATHS.map((p) => ({ method: p.split(' / '), method_label: p, unit: 'u', score: 1 })),
      subjects: [
        { label: 'A', results: scores(0) },
        { label: 'B', results: scores(1) }
      ],
      ...(indicators ? { translations: { indicators } } : {})
    },
    options: { figures: { heatmap: true, radar: true } },
    language: 'de'
  }
}

describe('indicator names on the comparison charts', () => {
  it('are the names the document prints, translated where the report has a translation', async () => {
    const german = { [PATHS[0]]: 'Klimawandel', [PATHS[1]]: 'Versauerung' }
    const { figures } = await figuresFromSnapshot(snapshot(german), new Map())
    for (const key of ['heatmap', 'radar']) {
      expect(figures[key]).toContain('Klimawandel')
      expect(figures[key]).toContain('Versauerung')
      expect(figures[key]).not.toContain('"climate change"')
      // An indicator the report has no translation for keeps the catalogue's short name.
      expect(figures[key]).toContain('land use')
    }
  })

  it('fall back to the catalogue’s short names in a snapshot without the map', async () => {
    const { figures } = await figuresFromSnapshot(snapshot(), new Map())
    expect(figures.heatmap).toContain('climate change')
  })
})
