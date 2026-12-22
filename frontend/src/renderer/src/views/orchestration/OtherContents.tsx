/**
 * The import preview's list of contents not read as a mass or a volume: each count, area and length unit the
 * cells write, with its rows and a few of the cells as written. A content sold by the metre ("30 m") and a
 * misspelt unit ("75 m" for 75 ml) read alike; only a person looking at the cells tells them apart.
 */
import type { Preview } from './api'

const KIND_WORD: Record<string, string> = { count: 'Counted', area: 'Area', length: 'Length' }

export default function OtherContents({
  counted
}: {
  counted: NonNullable<Preview['counted']>
}): JSX.Element {
  return (
    <div className="hint-sm orch-preview-counted" aria-label="Contents read as counts, areas or lengths">
      Contents not read as a mass or a volume:
      <ul className="orch-preview-kinds">
        {counted.map((c) => (
          <li key={`${c.kind ?? 'count'}:${c.unit}`}>
            {KIND_WORD[c.kind ?? 'count'] ?? c.kind} in {c.unit}: {c.rows} {c.rows === 1 ? 'row' : 'rows'}
            {c.examples?.length
              ? `, e.g. ${c.examples.map((e) => `row ${e.row} “${e.text}”`).join(', ')}`
              : ''}
          </li>
        ))}
      </ul>
      Should one of them be a mass or a volume, its unit is misspelt in the list.
    </div>
  )
}
