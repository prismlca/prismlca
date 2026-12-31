import { describe, expect, it } from 'vitest'

import { pictureHeader } from './pictureHeader'

const pad = (b: Buffer): Buffer => Buffer.concat([b, Buffer.alloc(64)])

const jpeg = (width: number, height: number): Buffer => {
  const app = Buffer.from([0xff, 0xe0, 0, 4, 0, 0])
  const frame = Buffer.from([0xff, 0xc2, 0, 11, 8, 0, 0, 0, 0, 1, 1, 0x11, 0])
  frame.writeUInt16BE(height, 5)
  frame.writeUInt16BE(width, 7)
  return pad(Buffer.concat([Buffer.from([0xff, 0xd8]), app, frame]))
}
const png = (width: number, height: number): Buffer => {
  const b = Buffer.alloc(24)
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(b)
  b.writeUInt32BE(13, 8)
  b.write('IHDR', 12, 'latin1')
  b.writeUInt32BE(width, 16)
  b.writeUInt32BE(height, 20)
  return pad(b)
}
const webp = (chunk: string, body: Buffer): Buffer =>
  pad(Buffer.concat([Buffer.from('RIFF\0\0\0\0WEBP', 'latin1'), Buffer.from(chunk), Buffer.alloc(4), body]))
const vp8x = (flags: number): Buffer => webp('VP8X', Buffer.from([flags, 0, 0, 0, 0x1f, 3, 0, 0x57, 2, 0]))

describe('pictureHeader', () => {
  it.each([
    ['a JPEG', jpeg(800, 600), 'image/jpeg', 800, 600],
    ['a PNG', png(640, 480), 'image/png', 640, 480],
    ['an extended WebP', vp8x(0x10), 'image/webp', 800, 600],
    ['a lossless WebP', webp('VP8L', Buffer.from([0x2f, 0x1f, 0xc3, 0x95, 0])), 'image/webp', 800, 600],
    [
      'a lossy WebP',
      webp('VP8 ', Buffer.from([0, 0, 0, 0x9d, 1, 0x2a, 0x20, 3, 0x58, 2])),
      'image/webp',
      800,
      600
    ]
  ])('reads %s', (_what, file, type, width, height) => {
    expect(pictureHeader(file)).toEqual({ type, width, height })
  })

  it.each([
    ['SVG', Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="x()"></svg>'.padEnd(99))],
    ['a web page', Buffer.from('<!doctype html><title>404</title>'.padEnd(99))],
    ['a GIF', pad(Buffer.from('GIF89a'))],
    ['an AVIF', pad(Buffer.from('\0\0\0 ftypavif', 'latin1'))],
    ['a moving WebP', vp8x(0x12)],
    ['a JPEG without a frame', pad(Buffer.from([0xff, 0xd8, 0xff, 0xda, 0, 4]))],
    ['next to nothing', Buffer.from([0xff, 0xd8, 0xff])]
  ])('refuses %s', (_what, file) => {
    expect(() => pictureHeader(file)).toThrow('no JPEG, PNG or still WebP')
  })

  it.each([
    ['too wide', png(20_000, 10)],
    ['too many pixels', png(9_000, 9_000)],
    ['empty', png(0, 10)]
  ])('refuses one that is %s before anything decodes it', (_what, file) => {
    expect(() => pictureHeader(file)).toThrow('too large')
  })
})
