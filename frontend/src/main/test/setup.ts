/**
 * Before every node test: the provider admission (main/ai/providers/admission.ts) is process state — a
 * pause one test's overloaded provider set would hold the next test's requests, and a pause timer set
 * under real timers never ends inside a test that fakes them.
 */
import { afterEach } from 'vitest'

import { _resetAdmissionForTests } from '../ai/providers/admission'

afterEach(() => {
  _resetAdmissionForTests()
})
