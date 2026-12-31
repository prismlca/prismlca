/**
 * What a downloaded file is, read from its first bytes: a JPEG, PNG or still WebP with its width and height. The
 * server's word (its content type) and the address's ending decide nothing. Everything else — SVG, which can carry
 * scripts and further addresses, GIF, AVIF, a web page — is refused here, before anything decodes it, and so is a
 * picture whose size would unpack to an unreasonable amount of memory.
 */
import { PhotoError } from './address'

export type PictureType = 'image/jpeg' | 'image/png' | 'image/webp'

export interface PictureHeader {
  type: PictureType
  width: number
  height: number
}

export const MAX_SIDE = 10_000
export const MAX_PIXELS = 40_000_000

function jpegSize(b: Buffer): [number, number] | null {
  let at = 2
  while (at + 9 < b.length) {
    if (b[at] !== 0xff) return null
    const marker = b[at + 1]
    if (marker === 0xff) {
      at += 1 // a fill byte
      continue
    }
    // C0–CF start a frame, but for the tables C4 and CC and the reserved C8.
    if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc)
      return [b.readUInt16BE(at + 7), b.readUInt16BE(at + 5)]
    if (marker === 0xda || marker < 0xc0) return null
    at += 2 + b.readUInt16BE(at + 2)
  }
  return null
}

function webpSize(b: Buffer): [number, number] | null {
  const chunk = b.toString('latin1', 12, 16)
  if (chunk === 'VP8X') return b[20] & 0x02 ? null : [b.readUIntLE(24, 3) + 1, b.readUIntLE(27, 3) + 1]
  if (chunk === 'VP8L' && b[20] === 0x2f) {
    const bits = b.readUInt32LE(21)
    return [(bits & 0x3fff) + 1, ((bits >>> 14) & 0x3fff) + 1]
  }
  if (chunk === 'VP8 ' && b.readUIntBE(23, 3) === 0x9d012a)
    return [b.readUInt16LE(26) & 0x3fff, b.readUInt16LE(28) & 0x3fff]
  return null
}

const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])

export function pictureHeader(b: Buffer): PictureHeader {
  let type: PictureType | null = null
  let size: [number, number] | null = null
  if (b.length >= 32) {
    if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) {
      type = 'image/jpeg'
      size = jpegSize(b)
    } else if (b.subarray(0, 8).equals(PNG) && b.toString('latin1', 12, 16) === 'IHDR') {
      type = 'image/png'
      size = [b.readUInt32BE(16), b.readUInt32BE(20)]
    } else if (b.toString('latin1', 0, 4) === 'RIFF' && b.toString('latin1', 8, 12) === 'WEBP') {
      type = 'image/webp'
      size = webpSize(b)
    }
  }
  if (!type || !size) throw new PhotoError('The file is no JPEG, PNG or still WebP picture.')
  const [width, height] = size
  if (!width || !height || width > MAX_SIDE || height > MAX_SIDE || width * height > MAX_PIXELS)
    throw new PhotoError(`The picture is too large (${width} × ${height} pixels).`)
  return { type, width, height }
}
