import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanEnv } from './app'
import { KEY_VARS } from '../scripts/control-prism/facts'

vi.mock('electron', () => ({ app: { getPath: () => '/tmp/prism-e2e-app-test' }, safeStorage: {} }))
const { KEY_ENV_VARS } = await import('../src/main/secrets')

describe('cleanEnv', () => {
  const saved = { ...process.env }
  afterEach(() => {
    process.env = { ...saved }
  })

  it('keeps an import path of the calling shell from the backend', () => {
    process.env.PYTHONPATH = '/another/checkout/backend/src'
    process.env.PYTHONPATHS_NOTE = 'kept'
    const env = cleanEnv()
    expect(env.PYTHONPATH).toBeUndefined()
    expect(env.PYTHONPATHS_NOTE).toBe('kept')
    expect(env.PATH).toBe(process.env.PATH)
  })

  it('keeps every provider key of the calling shell from the app, and knows every one the app reads', () => {
    expect(KEY_ENV_VARS.filter((name) => !KEY_VARS.includes(name))).toEqual([])
    for (const name of KEY_VARS) process.env[name] = 'from-the-shell'
    const env = cleanEnv()
    expect(KEY_VARS.filter((name) => name in env)).toEqual([])
  })
})
