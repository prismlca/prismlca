/**
 * What a turn's own user message is made of: the text, the photo of a batch run's product, and the attached files, in
 * that order. A message with neither photo nor file stays plain text. Files that cannot be read become a line that
 * says so, and the turn goes on.
 */
import type { AttachmentMeta } from '../../shared/ipc'
import { attachmentParts } from './attachments'
import type { ApiRaw } from './execute'
import { photoParts, type ProductPhoto } from './productPhoto'
import type { ChatMessage } from './providers/types'

export async function userMessageContent(
  text: string,
  productPhoto: ProductPhoto | undefined,
  attached: AttachmentMeta[],
  apiRaw: ApiRaw,
  vision: boolean
): Promise<ChatMessage['content']> {
  const photo = photoParts(productPhoto, { vision })
  if (!attached.length && !photo.length) return text
  const files = attached.length
    ? await attachmentParts(attached, apiRaw, { vision }).catch(() => [
        { type: 'text', text: '[the attached files could not be read]' }
      ])
    : []
  return [{ type: 'text', text }, ...photo, ...files]
}
