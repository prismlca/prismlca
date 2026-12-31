/** What an unattended run's policy (unattended.ts) hands to the review tool, for the tool context of the run. */
import type { ToolCtx } from './tools/context'
import type { UnattendedPolicy } from './unattended'

/** Every field is named, so a chat's context, which has no policy, holds none of them. */
export const reviewHooks = (
  p: UnattendedPolicy | undefined
): Pick<ToolCtx, 'reviewFrame' | 'reviewPast' | 'reviewAside' | 'reviewReference' | 'beforeReview'> => ({
  reviewFrame: p?.reviewFrame,
  reviewPast: p?.reviewPast,
  reviewAside: p?.reviewAside,
  reviewReference: p?.reviewReference,
  beforeReview: p?.beforeReview
})
