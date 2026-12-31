/**
 * Where a total comes from, as one picture: every product of the open part of the tree by its size, inside its family
 * and category — as a treemap, or as a sunburst whose rings are the levels. A click opens the category or family; a
 * credit cannot be drawn as an area and is left out, which the caller says.
 */
import { useMemo } from 'react'

import { cssVar } from '../../lib/cssVar'
import { escapeHtml, tooltipBeside } from '../../lib/charts/tooltip'
import { useEChart, type ChartRegistry } from '../../lib/charts/useEChart'
import { useThemeKey } from '../../lib/charts/useThemeKey'
import type { ChartItem } from './assortmentApi'
import { depthOf, fits, ringed, shapes, type TreeShape } from './assortmentTree'
import { footprintText, percentText } from './assortmentText'

export type TreeKind = 'treemap' | 'sunburst'

interface Props {
  items: ChartItem[]
  unit: string | null
  kind: TreeKind
  /** Which colour each branch has, kept by the page. */
  colors: Map<string, string>
  registry: ChartRegistry
  onOpen: (node: string) => void
}

interface Hit {
  data?: Partial<TreeShape>
  value?: number
  treePathInfo?: { name: string }[]
}

interface Placed {
  rect: { width: number; height: number }
  text: string
}

/** Width of a character and height of a line of a name in the treemap, in px. */
const CHAR = 6.6
const LINE = 15

/** The names a hover shows above the shape's own: the way down to it, without the levels that only fill a ring. */
const wayTo = (p: Hit): string[] => {
  const names = (p.treePathInfo ?? []).slice(1, -1).map((x) => x.name)
  return names.filter((n, i) => n !== p.data?.name && names.indexOf(n) === i)
}

export default function TreeChart({ items, unit, kind, colors, registry, onOpen }: Props): JSX.Element {
  const themeKey = useThemeKey()
  const data = useMemo(() => shapes(items, colors), [items, colors])
  const total = data.reduce((n, d) => n + d.value, 0)
  const ref = useEChart(
    'tree',
    registry,
    (el) => {
      const surface = cssVar('--surface', '#ffffff')
      const text = cssVar('--text', '#1c262b')
      const share = (v: number): string => percentText(total > 0 ? v / total : null)
      const rings = depthOf(data)
      // The products' ring is narrow, what holds them has the room for its name.
      const [hole, inner, outer] = [17, 56, 68]
      const half = Math.min(el.clientWidth, el.clientHeight) / 2 || 220
      const thick = (((inner - hole) / 100) * half) / Math.max(1, rings - 1)
      // Along the arc where it is long enough for a name, across the ring elsewhere.
      const along = (all: TreeShape[], depth = 0): TreeShape[] =>
        all.map((s) => {
          const arc = (s.value / total) * 2 * Math.PI * ((hole / 100) * half + depth * thick)
          // A product's name stands outside, on the page and not on its area.
          const label = !s.children
            ? { ...s.label, color: text }
            : !s.filler && arc > thick * 1.2
              ? { ...s.label, rotate: 'tangential' as const, width: arc * 0.8 }
              : s.label
          return { ...s, label, ...(s.children ? { children: along(s.children, depth + 1) } : {}) }
        })
      const ring = (i: number): string => `${hole + ((inner - hole) * i) / Math.max(1, rings - 1)}%`
      return {
        textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
        tooltip: {
          ...tooltipBeside(el),
          formatter: (p: Hit) =>
            p.data?.name
              ? `${wayTo(p).length ? `<div style="opacity:.7">${escapeHtml(wayTo(p).join(' › '))}</div>` : ''}` +
                `<b>${escapeHtml(p.data.name)}</b><br>` +
                `${escapeHtml(footprintText(p.value ?? 0, unit))} · ${share(p.value ?? 0)}`
              : ''
        },
        title:
          kind === 'sunburst'
            ? {
                text: footprintText(total, unit).replace(' ', '\n'),
                left: 'center',
                top: 'middle',
                textStyle: { color: text, fontSize: 13, lineHeight: 16 }
              }
            : undefined,
        series: [
          kind === 'treemap'
            ? {
                type: 'treemap',
                data,
                nodeClick: false,
                roam: false,
                breadcrumb: { show: false },
                left: 0,
                right: 0,
                top: 0,
                bottom: 0,
                animationDurationUpdate: 250,
                label: {
                  fontSize: 12,
                  lineHeight: LINE,
                  overflow: 'break',
                  formatter: (p: Hit) => `${p.data?.name ?? ''}\n${share(p.value ?? 0)}`
                },
                // A name that does not fit its area is put out of sight, or ECharts runs it over the next one;
                // the tooltip has it.
                labelLayout: (p: Placed) =>
                  fits(p.text, p.rect.width - 8, p.rect.height - 4, CHAR, LINE) ? {} : { x: -9999 },
                itemStyle: { borderColor: surface, borderWidth: 0, gapWidth: 1 },
                levels: [
                  { itemStyle: { borderColor: surface, borderWidth: 0, gapWidth: 5 } },
                  {
                    upperLabel: {
                      show: true,
                      height: 22,
                      fontSize: 12,
                      fontWeight: 600,
                      color: text,
                      formatter: (p: Hit) => `${p.data?.name ?? ''}  ${share(p.value ?? 0)}`
                    },
                    itemStyle: { borderColor: surface, gapWidth: 2, borderWidth: 0 }
                  },
                  { itemStyle: { gapWidth: 1, borderWidth: 0 } }
                ]
              }
            : {
                type: 'sunburst',
                data: along(ringed(data)),
                nodeClick: false,
                sort: undefined,
                animationDurationUpdate: 250,
                itemStyle: { borderColor: surface, borderWidth: 1 },
                emphasis: { focus: 'ancestor' },
                label: {
                  fontSize: 11,
                  minAngle: 9,
                  overflow: 'truncate',
                  width: thick - 6
                },
                levels: [
                  {},
                  ...Array.from({ length: Math.max(0, rings - 1) }, (_, i) => ({
                    r0: ring(i),
                    r: ring(i + 1)
                  })),
                  {
                    r0: ring(rings - 1),
                    r: `${outer}%`,
                    label: {
                      position: 'outside' as const,
                      rotate: 0,
                      distance: 8,
                      minAngle: 5,
                      width: Math.max(60, Math.min(260, el.clientWidth / 2 - (outer / 100) * half - 16)),
                      formatter: (p: Hit) => `${p.data?.name ?? ''}  ${share(p.value ?? 0)}`
                    }
                  }
                ],
                labelLayout: { hideOverlap: true }
              }
        ]
      }
    },
    [data, total, unit, kind, themeKey],
    (chart) =>
      chart.on('click', (p) => {
        const hit = (p as Hit).data
        if (hit?.opens) onOpen(hit.opens)
      })
  )
  return (
    <div
      className="orch-tree-chart"
      ref={ref}
      role="img"
      aria-label={kind === 'treemap' ? 'Treemap of the footprint' : 'Sunburst of the footprint'}
    />
  )
}
