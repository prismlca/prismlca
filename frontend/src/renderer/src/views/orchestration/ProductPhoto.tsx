/**
 * A product's photo in its panel: the saved picture with where and when it was fetched, or why there is none yet.
 * Shown from the workspace, never from the web.
 */
import { useEffect, useState } from 'react'

import { localTime } from './api'
import { productPhoto, type ProductPhotoState } from './photosApi'

const hostOf = (url: string): string => {
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

export default function ProductPhoto({
  productId,
  name,
  photo
}: {
  productId: string
  name: string
  photo: ProductPhotoState | null | undefined
}): JSX.Element | null {
  const saved = photo?.saved ?? null
  const [picture, setPicture] = useState<{ sha256: string; src: string } | null>(null)
  const [gone, setGone] = useState(false)
  const sha256 = saved?.sha256

  useEffect(() => {
    let live = true
    setGone(false)
    if (!sha256) return
    productPhoto(productId)
      .then((r) => live && setPicture({ sha256, src: `data:image/jpeg;base64,${r.data_b64}` }))
      .catch(() => live && setGone(true))
    return () => {
      live = false
    }
  }, [productId, sha256])

  if (!photo || (!saved && !photo.state)) return null
  return (
    <figure className="orch-photo">
      {saved && picture?.sha256 === saved.sha256 ? <img src={picture.src} alt={`Photo of ${name}`} /> : null}
      <figcaption className="hint-sm">
        {saved
          ? gone
            ? 'The saved photo is missing from the workspace or was changed there.'
            : `Photo from ${hostOf(saved.url)}, saved ${localTime(saved.fetched_at, false)}${
                saved.current ? '' : ' · from an earlier delivery'
              }`
          : null}
        {photo.state === 'waiting' ? (
          <span className="orch-photo-state">
            {saved ? 'The new photo is not fetched yet.' : 'The photo is not fetched yet.'}
          </span>
        ) : null}
        {photo.state === 'failed' ? (
          <span className="orch-photo-state">
            The photo could not be fetched: {photo.reason ?? 'unknown'}
          </span>
        ) : null}
      </figcaption>
    </figure>
  )
}
