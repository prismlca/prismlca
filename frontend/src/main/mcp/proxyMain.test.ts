/**
 * Pins the bridge's Chromium settings. The GPU-in-process switch looks like a tuning flag that could
 * go; prepareBridgeProcess says what it prevents. What a unit test cannot show — that the bridge then
 * survives the death of its helper processes — was measured on a running bridge.
 */
import { describe, expect, it, vi } from 'vitest'

const disableHardwareAcceleration = vi.fn()
const appendSwitch = vi.fn()

vi.mock('electron', () => ({
  app: { disableHardwareAcceleration, commandLine: { appendSwitch } }
}))

const { prepareBridgeProcess } = await import('./proxyMain')

describe('prepareBridgeProcess', () => {
  it('switches hardware acceleration off and keeps the GPU inside the bridge process', () => {
    prepareBridgeProcess()
    expect(disableHardwareAcceleration).toHaveBeenCalledOnce()
    expect(appendSwitch).toHaveBeenCalledWith('in-process-gpu')
  })
})
