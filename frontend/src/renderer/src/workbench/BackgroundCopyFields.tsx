/**
 * Which workspace to copy background data from, and which of its databases. `none` is the first entry of the
 * list where copying is one way among others.
 */
import { fmtInt } from '../lib/format'
import { type BackgroundChoice, type BackgroundSourceInfo, wholeSource } from '../lib/backgroundSources'

export default function BackgroundCopyFields({
  sources,
  value,
  onChange,
  none
}: {
  sources: BackgroundSourceInfo[]
  value: BackgroundChoice | null
  onChange: (value: BackgroundChoice | null) => void
  none?: string
}): JSX.Element {
  const source = sources.find((s) => s.workspace === value?.workspace)
  const toggle = (name: string, on: boolean): void => {
    if (!source || !value) return
    const kept = source.databases
      .map((d) => d.name)
      .filter((n) => (n === name ? on : value.databases.includes(n)))
    onChange({ ...value, databases: kept })
  }
  return (
    <>
      <label className="mfield">
        <span>Background data</span>
        <select
          value={value?.workspace ?? ''}
          onChange={(e) => {
            const next = sources.find((s) => s.workspace === e.target.value)
            onChange(next ? wholeSource(next) : null)
          }}
        >
          {none ? <option value="">{none}</option> : null}
          {sources.map((s) => (
            <option key={s.workspace} value={s.workspace}>
              Copy from “{s.workspace}”
            </option>
          ))}
        </select>
      </label>
      {source && value ? (
        <div className="copy-choice" role="group" aria-label="Databases to copy">
          {source.databases.map((d) => (
            <label key={d.name}>
              <input
                type="checkbox"
                checked={value.databases.includes(d.name)}
                onChange={(e) => toggle(d.name, e.target.checked)}
              />
              <span>
                {d.label}{' '}
                <span className="muted">
                  · {fmtInt(d.activities)} datasets{d.indexed ? '' : ' · search index is built afterwards'}
                </span>
              </span>
            </label>
          ))}
          <p className="modal-note">
            Elementary flows, impact methods and search indexes come along. Models, My processes and your own
            impact methods stay behind. The copy is independent of “{source.workspace}” and takes up to{' '}
            {(source.max_bytes / 1e9).toFixed(1)} GB on disk.
          </p>
        </div>
      ) : null}
    </>
  )
}
