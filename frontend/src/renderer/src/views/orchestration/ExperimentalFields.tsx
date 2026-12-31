/**
 * The orchestration mode's switch on the General settings page, and the way to remove its data. Off by
 * default. Switching it off hides the page and stops its model calls; the portfolios stay where they
 * are until you remove them here, and removing them deletes the mode's own folder in the workspace and
 * nothing else — no model, no background database, no setting.
 */
import { useEffect, useState } from 'react'

import { setAS, useAppSettings } from '../../lib/appSettings'
import { useKeyChord } from '../../lib/keyChord'
import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import { orch } from './api'
import { standingsChanged } from './ModelStandingBar'
import StorageLine from './StorageLine'

const CHORD = 0x746033d0

export function ExperimentalFields(): JSX.Element | null {
  const unlocked = useAppSettings().experimentalUnlocked === true
  useKeyChord(CHORD, !unlocked, () => setAS({ experimentalUnlocked: true }))
  useEffect(() => {
    if (unlocked) return
    void orch
      .dataState()
      .then((r) => {
        if (r.exists) setAS({ experimentalUnlocked: true })
      })
      .catch(() => undefined)
  }, [unlocked])
  return unlocked ? <OrchestrationFields /> : null
}

function OrchestrationFields(): JSX.Element {
  const on = useAppSettings().orchestrationEnabled === true
  const photos = useAppSettings().productPhotosEnabled === true
  const [exists, setExists] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)
  const [note, setNote] = useState<string | null>(null)

  useEffect(() => {
    void orch
      .dataState()
      .then((r) => setExists(r.exists))
      .catch(() => setExists(false))
  }, [on])

  const askRemove = (): void =>
    setConfirm({
      title: 'Remove the orchestration data?',
      message:
        'Every portfolio of this workspace is deleted: the imported lists, their products, tree, families, ' +
        'profiles and rules. Models, background databases and settings are not touched.',
      confirmLabel: 'Remove orchestration data',
      danger: true,
      onConfirm: () => {
        void orch
          .removeData()
          .then((r) => {
            setExists(false)
            standingsChanged() // the bar over the canvas below names a portfolio that is gone
            setNote(
              r.removed
                ? 'The orchestration data of this workspace was removed.'
                : 'There was nothing to remove.'
            )
          })
          .catch((e: unknown) => setNote(e instanceof Error ? e.message : String(e)))
      }
    })

  return (
    <>
      <h4>Experimental</h4>
      <label className="settings-field">
        <span>Orchestration mode</span>
        <input
          type="checkbox"
          style={{ width: 'auto' }}
          checked={on}
          onChange={(e) => setAS({ orchestrationEnabled: e.target.checked })}
        />
      </label>
      <p className="settings-hint">
        Adds an Orchestration page for whole product ranges: import a product list, sort it into a tree and
        into product families, and let AI workers build and update one model per product. Unfinished and may
        change. Switching it on or off changes no model, and neither does removing its data below.
      </p>
      {on ? (
        <>
          <label className="settings-field">
            <span>Product photos from the web</span>
            <input
              type="checkbox"
              style={{ width: 'auto' }}
              checked={photos}
              onChange={(e) => setAS({ productPhotosEnabled: e.target.checked })}
            />
          </label>
          <p className="settings-hint">
            Lets you fetch the photos a product list gives addresses for, on a click that names the servers.
            Each server sees your IP address, the photo’s address and the PrismLCA version. The photos are
            saved in the workspace. While this is on, an AI worker that builds or changes a product’s model
            gets its photo, so the photo goes to your AI provider with the product’s other data.
          </p>
        </>
      ) : null}
      {exists ? <StorageLine /> : null}
      {exists ? (
        <div className="settings-field">
          <span>Orchestration data of this workspace</span>
          <button className="btn sm" onClick={askRemove}>
            Remove…
          </button>
        </div>
      ) : null}
      {note ? <p className="settings-hint">{note}</p> : null}
      {confirm ? <ConfirmDialog spec={confirm} onClose={() => setConfirm(null)} /> : null}
    </>
  )
}
