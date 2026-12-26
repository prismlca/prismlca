/**
 * The question before a batch run: what it builds first, spends and sends (runPreview.ts), with the pilots to
 * change by hand (PilotChooser). It can be answered only while the text says what the run would do: not while a
 * changed choice is being planned.
 */
import ConfirmDialog from '../ConfirmDialog'
import PilotChooser from './PilotChooser'
import { previewText } from './runPreview'
import type { BuildRun } from './useBuildRun'

export default function BuildDialog({ build }: { build: BuildRun }): JSX.Element | null {
  const { asked } = build
  if (!asked) return null
  const n = asked.preview.products
  return (
    <ConfirmDialog
      className="orch-build"
      spec={{
        title: n === 1 ? 'Build a model for 1 product?' : `Build models for ${n} products?`,
        message: previewText(asked.preview, build.provider),
        confirmLabel: 'Build models',
        onConfirm: build.start
      }}
      blocked={asked.planning}
      onClose={build.close}
    >
      <PilotChooser
        preview={asked.preview}
        choice={asked.choice}
        busy={asked.planning}
        onChoose={(choice) => void build.choose(choice)}
      />
      {asked.error ? (
        <div className="wb-error" role="alert">
          {asked.error}
        </div>
      ) : null}
    </ConfirmDialog>
  )
}
