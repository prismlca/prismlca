/**
 * The spread within each family as a chart: a row per family, a point per product, the median as a line and the
 * literature range as a band behind them, so a result far from its family's others is seen at once. The rows go by
 * name: products of different families are not ranked against each other. A click on a point opens its model.
 */
import type { CustomSeriesRenderItemAPI, CustomSeriesRenderItemReturn } from 'echarts'

import { cssVar } from '../../lib/cssVar'
import { escapeHtml, tooltipBeside } from '../../lib/charts/tooltip'
import { useEChart, type ChartRegistry } from '../../lib/charts/useEChart'
import { useThemeKey } from '../../lib/charts/useThemeKey'
import { LIGHT_LABEL, resultText, type ResultPoint } from './reviewApi'
import { needsLog, type SpreadRow } from './spreadPoints'

const ROW = 24

interface Props {
  rows: SpreadRow[]
  /** The unit of the axis, with what the values are per. */
  unit: string
  registry: ChartRegistry
  onOpen: (point: ResultPoint) => void
}

export default function SpreadChart({ rows, unit, registry, onOpen }: Props): JSX.Element {
  const themeKey = useThemeKey()
  const height = rows.length * ROW + 62
  const ref = useEChart(
    'spread',
    registry,
    (el) => {
      const [text, muted, line] = [
        cssVar('--text', '#1c262b'),
        cssVar('--muted', '#5d6b73'),
        cssVar('--border', '#dfe4e6')
      ]
      const [point, band] = [cssVar('--navy', '#2f4e66'), cssVar('--green', '#93c120')]
      const log = needsLog(rows)
      // The ends of a literature range are drawn too: they count for the axis.
      const all = rows.flatMap((r) => [
        ...r.points.map((p) => p.value),
        ...[r.range?.low, r.range?.high].filter((v): v is number => v != null && (!log || v > 0))
      ])
      const name = (r: SpreadRow): string => r.family ?? 'Without a family'
      const ends = (r: SpreadRow): string =>
        r.range
          ? r.range.low === null
            ? `up to ${resultText(r.range.high)}`
            : r.range.high === null
              ? `from ${resultText(r.range.low)}`
              : `${resultText(r.range.low)} – ${resultText(r.range.high)}`
          : ''
      const shape =
        (draw: (x: (v: number) => number, y: number, i: number) => CustomSeriesRenderItemReturn) =>
        (_: unknown, api: CustomSeriesRenderItemAPI): CustomSeriesRenderItemReturn => {
          const i = Number(api.value(1))
          return draw((v) => api.coord([v, i])[0], api.coord([rows[i].median, i])[1], i)
        }
      const left = Math.min(230, el.clientWidth * 0.3)
      const box = (): { x: number; width: number } => ({ x: left, width: el.clientWidth - left - 24 })
      return {
        textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
        animationDuration: 250,
        grid: { left, right: 24, top: 8, bottom: 44 },
        tooltip: {
          ...tooltipBeside(el),
          formatter: (p: {
            seriesName?: string
            dataIndex: number
            data?: { of?: SpreadRow['points'][0] }
          }) => {
            const own = p.data?.of
            if (own)
              return (
                `<b>${escapeHtml(own.point.name)}</b><br>${resultText(own.value)} ${escapeHtml(unit)}` +
                (own.point.light ? `<br>Review priority: ${LIGHT_LABEL[own.point.light].toLowerCase()}` : '')
              )
            const r = rows[p.dataIndex]
            return (
              `<b>${escapeHtml(name(r))}</b><br>Median ${resultText(r.median)} ${escapeHtml(unit)}, n = ${r.points.length}` +
              (r.range ? `<br>Literature ${ends(r)}, n = ${r.range.studies}` : '')
            )
          }
        },
        xAxis: {
          type: log ? 'log' : 'value',
          scale: true,
          // A log axis would reach out to the next power of ten, most of it empty.
          ...(log ? { min: Math.min(...all) / 1.5, max: Math.max(...all) * 1.5 } : {}),
          name: `${unit}${log ? ' (logarithmic)' : ''}`,
          nameLocation: 'middle',
          nameGap: 26,
          nameTextStyle: { color: muted, fontSize: 11 },
          axisLabel: {
            color: muted,
            fontSize: 11,
            formatter: (v: number) => resultText(v),
            showMinLabel: !log,
            showMaxLabel: !log,
            hideOverlap: true
          },
          splitLine: { lineStyle: { color: line } }
        },
        yAxis: {
          type: 'category',
          inverse: true,
          data: rows.map(name),
          axisTick: { show: false },
          axisLine: { lineStyle: { color: line } },
          axisLabel: { color: text, fontSize: 12, width: left - 14, overflow: 'truncate', interval: 0 },
          splitLine: { show: true, lineStyle: { color: line, opacity: 0.6 } }
        },
        series: [
          {
            name: 'Literature range',
            type: 'custom',
            // An open end reaches to the edge of the chart; the range counts for the axis only where it is closed.
            data: rows.map((r, i) => [
              r.range?.low ?? r.range?.high ?? r.median,
              i,
              r.range?.high ?? r.median
            ]),
            encode: { x: [0, 2], y: 1 },
            clip: true,
            renderItem: shape((x, y, i) => {
              const r = rows[i].range
              if (!r) return null
              const edge = box()
              const from = r.low === null || (log && r.low <= 0) ? edge.x : x(r.low)
              const to = r.high === null ? edge.x + edge.width : x(r.high)
              return {
                type: 'rect',
                shape: { x: from, y: y - 7, width: Math.max(2, to - from), height: 14, r: 3 },
                style: { fill: band, opacity: 0.3 }
              }
            })
          },
          {
            name: 'Median',
            type: 'custom',
            data: rows.map((r, i) => [r.median, i]),
            encode: { x: 0, y: 1 },
            renderItem: shape((x, y, i) => ({
              type: 'rect',
              shape: { x: x(rows[i].median) - 1, y: y - 9, width: 2, height: 18 },
              style: { fill: text, opacity: rows[i].points.length > 1 ? 0.75 : 0 }
            }))
          },
          {
            name: 'Product',
            type: 'scatter',
            symbolSize: 10,
            cursor: 'pointer',
            itemStyle: {
              color: point,
              opacity: 0.75,
              borderColor: cssVar('--surface', '#ffffff'),
              borderWidth: 1
            },
            emphasis: { scale: 1.4, itemStyle: { opacity: 1 } },
            data: rows.flatMap((r, i) => r.points.map((of) => ({ value: [of.value, i], of })))
          }
        ]
      }
    },
    [rows, unit, themeKey],
    (chart) =>
      chart.on('click', (p) => {
        const of = (p.data as { of?: SpreadRow['points'][0] } | undefined)?.of
        if (of) onOpen(of.point)
      })
  )
  return <div ref={ref} style={{ height }} role="img" aria-label="Chart of the spread per family" />
}
