/**
 * Decoding a downloaded picture where a flaw in the decoder reaches nothing.
 *
 * Picture decoders have had holes that a crafted file turns into running code. PrismLCA's main window runs outside
 * Chromium's sandbox, and the main process has the whole computer, so neither ever decodes a file from the internet.
 * A hidden window does: sandboxed, without a preload or Node, in a session of its own that lives in memory and
 * refuses every request. What it hands back is no file but the bare pixels, scaled down and laid on white; the main
 * process checks that there are exactly as many as the size says and encodes them into a new JPEG itself. Nothing the
 * server wrote is left in it: no metadata, no appended data, no byte of the original file.
 */
import { BrowserWindow, nativeImage, session } from 'electron'

import { PhotoError } from './address'
import type { PictureType } from './pictureHeader'

/** The longest edge a photo is kept with (backend orchestration/photos.py MAX_EDGE). */
export const MAX_EDGE = 1024
const QUALITY = 90
const DECODE_MS = 15_000
const PAGE = `data:text/html,${encodeURIComponent('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">')}`

/** Runs in the sandboxed page. */
const SCRIPT = `async (type, edge, text) => {
  const bytes = Uint8Array.from(atob(text), (c) => c.charCodeAt(0))
  const picture = await createImageBitmap(new Blob([bytes], { type }))
  const scale = Math.min(1, edge / Math.max(picture.width, picture.height))
  const width = Math.max(1, Math.round(picture.width * scale))
  const height = Math.max(1, Math.round(picture.height * scale))
  const paper = new OffscreenCanvas(width, height).getContext('2d')
  paper.fillStyle = '#fff'
  paper.fillRect(0, 0, width, height)
  paper.imageSmoothingQuality = 'high'
  paper.drawImage(picture, 0, 0, width, height)
  const rgba = paper.getImageData(0, 0, width, height).data
  let out = ''
  for (let i = 0; i < rgba.length; i += 32768) out += String.fromCharCode(...rgba.subarray(i, i + 32768))
  return { width, height, rgba: btoa(out) }
}`

/** The page's answer as a bitmap for nativeImage (blue first, opaque), or a PhotoError when it is not exactly the
 *  pixels of the size it names: the page may have been taken over, so nothing it says is trusted. */
export function bitmapFrom(answer: unknown): { width: number; height: number; bitmap: Buffer } {
  const a = (answer ?? {}) as { width?: unknown; height?: unknown; rgba?: unknown }
  const side = (n: unknown): n is number => Number.isInteger(n) && Number(n) >= 1 && Number(n) <= MAX_EDGE
  const bad = new PhotoError('The picture could not be read.')
  if (!side(a.width) || !side(a.height) || typeof a.rgba !== 'string') throw bad
  const size = a.width * a.height * 4
  if (a.rgba.length !== Math.ceil(size / 3) * 4) throw bad
  const bitmap = Buffer.from(a.rgba, 'base64')
  if (bitmap.length !== size) throw bad
  for (let i = 0; i < size; i += 4) {
    const red = bitmap[i]
    bitmap[i] = bitmap[i + 2]
    bitmap[i + 2] = red
    bitmap[i + 3] = 255
  }
  return { width: a.width, height: a.height, bitmap }
}

export class PhotoDecoder {
  private win: BrowserWindow | null = null
  private last: Promise<unknown> = Promise.resolve()

  /** `parent`: the main window; the hidden one closes with it, so it never keeps the app running. */
  constructor(private readonly parent: BrowserWindow | null) {}

  /** The picture as a JPEG encoded here. One after another: they share the window. */
  toJpeg(data: Buffer, type: PictureType): Promise<Buffer> {
    const turn = this.last.then(() => this.decode(data, type))
    this.last = turn.catch(() => undefined)
    return turn
  }

  close(): void {
    this.win?.destroy()
    this.win = null
  }

  private async open(): Promise<BrowserWindow> {
    if (this.win && !this.win.isDestroyed() && !this.win.webContents.isCrashed()) return this.win
    this.close()
    const own = session.fromPartition('photo-decoder')
    own.webRequest.onBeforeRequest((d, answer) => answer({ cancel: d.url !== PAGE }))
    own.setPermissionRequestHandler((_c, _p, answer) => answer(false))
    own.setPermissionCheckHandler(() => false)
    const win = new BrowserWindow({
      show: false,
      width: 100,
      height: 100,
      ...(this.parent && !this.parent.isDestroyed() ? { parent: this.parent } : {}),
      webPreferences: {
        session: own,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        webSecurity: true,
        webgl: false,
        spellcheck: false,
        disableDialogs: true,
        backgroundThrottling: false
      }
    })
    win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    // The one way out that the session's request filter does not see.
    win.webContents.setWebRTCIPHandlingPolicy('disable_non_proxied_udp')
    this.win = win
    await win.loadURL(PAGE)
    // After its own page is there, it goes nowhere else.
    win.webContents.on('will-navigate', (e) => e.preventDefault())
    return win
  }

  private async decode(data: Buffer, type: PictureType): Promise<Buffer> {
    const win = await this.open()
    let timer: NodeJS.Timeout | undefined
    let gone: (() => void) | undefined
    try {
      const answer = await Promise.race([
        win.webContents.executeJavaScript(
          `(${SCRIPT})('${type}', ${MAX_EDGE}, '${data.toString('base64')}')`
        ),
        new Promise((_ok, no) => {
          gone = () => no(new Error('gone'))
          win.webContents.once('render-process-gone', gone)
          win.once('closed', gone)
          timer = setTimeout(gone, DECODE_MS)
        })
      ])
      const { width, height, bitmap } = bitmapFrom(answer)
      return nativeImage.createFromBitmap(bitmap, { width, height }).toJPEG(QUALITY)
    } catch (e) {
      // Whatever went wrong in there, the next picture gets a fresh window.
      this.close()
      throw e instanceof PhotoError ? e : new PhotoError('The picture could not be read.')
    } finally {
      clearTimeout(timer)
      if (gone && !win.isDestroyed()) {
        win.webContents.removeListener('render-process-gone', gone)
        win.removeListener('closed', gone)
      }
    }
  }
}
