/**
 * What is said about a product's delivered values beside its model or its data: one line per value in doubt, and why
 * a result is not put per quantity. They are judged in the review queue (DoubtList.tsx).
 */
import type { ProductDoubt } from './doubtsApi'

function said(d: ProductDoubt): string {
  const value = `Delivered ${d.field_words}, ${d.delivered}`
  if (d.state === 'suspected')
    return `${value}: the worker takes it for wrong, likely ${d.likely}. Not judged yet.`
  if (d.state === 'right') return `${value}: judged right as delivered.`
  return `${value}: confirmed wrong${d.right_value ? `, right is ${d.right_value}` : ''}. To be corrected in the product list.`
}

export default function DoubtNotes({
  doubts,
  why
}: {
  doubts: ProductDoubt[] | null | undefined
  why?: string | null
}): JSX.Element | null {
  if (!doubts?.length && !why) return null
  return (
    <>
      {doubts?.map((d) => (
        <div key={d.id} className={`hint-sm orch-doubt-note ${d.state}`}>
          {said(d)}
          {d.after_build
            ? ` This was judged after the model was built, and its worker took ${d.likely}: build it again to use the judgement.`
            : ''}
        </div>
      ))}
      {why ? <div className="hint-sm orch-doubt-note wrong">{why}</div> : null}
    </>
  )
}
