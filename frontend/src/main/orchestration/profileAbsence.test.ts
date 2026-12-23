/**
 * A profile revision written before one of its keys existed lacks it for good. The backend reads such a gap as the
 * value its table gives it (orchestration/profile_format.py `ABSENT`) when it compares revisions, and decides by it
 * whether a model built on the older revision is outdated. That only holds if the readers here take a missing key as
 * that same value: the worker's briefing, the reviewer's frame, the study the worker starts from, the sources and
 * the run's limits read the same either way. The table is mirrored here; a key added there is added here.
 *
 * The distance of distribution has no such value: a profile without it briefs "? km", which no number says.
 */
import { describe, expect, it } from 'vitest'
import { allowedSources, briefingText } from './briefing'
import { followerCap, previewOf } from './costs'
import { studyPrefill } from './provision'
import { frameSettings } from './reviewFrame'
import type { Briefing, Profile } from './runRecords'

type Body = Record<string, unknown>

const NO_EQUIVALENT = Symbol('no equivalent')

/** profile_format.py `ABSENT`, as it stands. */
const ABSENT: Body = {
  purpose: '',
  background: { database: '' },
  methods: [],
  method_family: '',
  functional_unit: { primary: '', secondary: '' },
  boundary: '',
  stages: [],
  electricity: '',
  transport_defaults: { distribution_km: NO_EQUIVALENT, mode: '' },
  country_of_sale: '',
  allowed_sources: ['product data', 'knowledge base', 'background database'],
  web_research: false,
  reference_research: false,
  roles: { classify: '', pilot: '', follower: '', review: '', research: '' },
  concurrency: 4,
  budget_usd: 0,
  cost_cap_per_product_usd: { pilot: 0, follower: 0 },
  pilots_per_family: 2,
  best_seller_by: 'units',
  pilot_release: 'manual',
  followers_start: 'copy',
  share_precedents: true,
  done: { methods_computed: 'all', health_errors: 0, review: 'required' }
}

/** A profile that sets every key, none of them to what its absence means. */
const FULL: Body = {
  purpose: 'Compare the range',
  background: { database: 'bg' },
  methods: [['EF v3.1', 'climate change', 'GWP100']],
  method_family: 'EF v3.1',
  functional_unit: { primary: '1 bottle as sold', secondary: 'per kg of product' },
  boundary: 'cradle-to-grave',
  stages: ['raw materials', 'use'],
  electricity: 'grid mix of the country of sale',
  transport_defaults: { distribution_km: 300, mode: 'lorry' },
  country_of_sale: 'DE',
  allowed_sources: ['product data'],
  web_research: true,
  reference_research: true,
  roles: { classify: 'a', pilot: 'b', follower: 'c', review: 'd', research: 'e' },
  concurrency: 6,
  budget_usd: 50,
  cost_cap_per_product_usd: { pilot: 4, follower: 1.5 },
  pilots_per_family: 3,
  best_seller_by: 'revenue',
  pilot_release: 'automatic',
  followers_start: 'new',
  share_precedents: false,
  done: { methods_computed: 'all', health_errors: 2, review: 'required' }
}

const isObject = (v: unknown): v is Body => typeof v === 'object' && v !== null && !Array.isArray(v)

const paths = (body: Body, prefix: string[] = []): string[][] =>
  Object.entries(body).flatMap(([k, v]) => [[...prefix, k], ...(isObject(v) ? paths(v, [...prefix, k]) : [])])

const at = (body: Body, path: string[]): unknown =>
  path.reduce<unknown>((node, key) => (isObject(node) ? node[key] : undefined), body)

/** What a gap is read as: the table's value, its keys without an equivalent left out (profile_format.py `filled`). */
const meaning = (value: unknown): unknown =>
  isObject(value)
    ? Object.fromEntries(
        Object.entries(value)
          .filter(([, v]) => v !== NO_EQUIVALENT)
          .map(([k, v]) => [k, meaning(v)])
      )
    : structuredClone(value)

const setAt = (body: Body, path: string[], value: unknown): Body => {
  const out = structuredClone(body)
  const parent = at(out, path.slice(0, -1)) as Body
  if (value === undefined) delete parent[path[path.length - 1]]
  else parent[path[path.length - 1]] = value
  return out
}

const briefing = (body: Body): Briefing => ({
  run: { id: 'run-1', title: 'December', settings: {} },
  task: { id: 't-1', attempts: 0, chat_id: null },
  product: { id: 'p-1', key: 'A-100', revision: 'rev-1', fields: { name: 'Shampoo 250 ml' }, provenance: {} },
  profile: { rev: 1, body: body as Profile },
  rules: { rev: 1, rules: [], skills: [] },
  family: { key: null, path: [] },
  knowledge: [],
  previous_attempt: null
})

/** Everything these readers make of a profile. */
const read = (body: Body): unknown => {
  const p = body as Profile & { concurrency?: number }
  return {
    briefing: briefingText(briefing(body), { model: 'Shampoo', capUsd: 3 }),
    frame: frameSettings(p),
    study: studyPrefill(p),
    sources: allowedSources(p),
    preview: previewOf(p, 5, 0.2, 10),
    followerCap: followerCap(p)
  }
}

describe('a profile key missing from an older revision', () => {
  it('is mirrored for every key the profile sets', () => {
    expect(paths(FULL).filter((path) => at(ABSENT, path) === undefined)).toEqual([])
  })

  it.each(paths(FULL).map((path) => [path.join('.'), path] as const))(
    '%s reads as what the backend takes it for',
    (_name, path) => {
      const absent = at(ABSENT, path)
      const without = setAt(FULL, path, undefined)
      if (absent === NO_EQUIVALENT) {
        // validate writes 0 for it, and 0 km is an instruction where a gap is none.
        expect(read(without)).not.toEqual(read(setAt(FULL, path, 0)))
        return
      }
      expect(read(without)).toEqual(read(setAt(FULL, path, meaning(absent))))
    }
  )

  it('of distribution briefs no distance at all, not none', () => {
    const text = (body: Body): string => briefingText(briefing(body), { model: 'Shampoo', capUsd: 3 })
    expect(text(setAt(FULL, ['transport_defaults', 'distribution_km'], undefined))).toContain(
      'distribution ? km by lorry'
    )
    expect(text(setAt(FULL, ['transport_defaults', 'distribution_km'], 0))).toContain(
      'distribution 0 km by lorry'
    )
  })
})
