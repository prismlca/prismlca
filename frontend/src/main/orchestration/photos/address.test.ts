import type { LookupAddress } from 'node:dns'
import { describe, expect, it } from 'vitest'

import { checkAddress, isPublicAddress, PhotoError, publicLookup } from './address'

const AGREED = new Set(['cdn.example.com'])

describe('checkAddress', () => {
  it('takes an https address on an agreed server', () => {
    expect(checkAddress('https://CDN.example.com:443/a/b?w=1', AGREED).href).toBe(
      'https://cdn.example.com/a/b?w=1'
    )
  })

  it.each([
    ['http', 'http://cdn.example.com/a'],
    ['a file', 'file:///etc/passwd'],
    ['a data URL', 'data:image/png;base64,AAAA'],
    ['a script', 'javascript:alert(1)'],
    ['a login', 'https://user:pw@cdn.example.com/a'],
    ['another port', 'https://cdn.example.com:8443/a'],
    ['an address by number', 'https://127.0.0.1/a'],
    ['the same in one number', 'https://2130706433/a'],
    ['the same in hex', 'https://0x7f.1/a'],
    ['IPv6', 'https://[::1]/a'],
    ['a server nobody agreed to', 'https://evil.example/a'],
    ['a look-alike', 'https://cdn.example.com.evil.example/a'],
    ['no address', 'photo.jpg'],
    ['one too long', `https://cdn.example.com/${'a'.repeat(3000)}`]
  ])('refuses %s', (_what, address) => {
    const agreed = new Set([...AGREED, '127.0.0.1', '[::1]'])
    expect(() => checkAddress(address, agreed)).toThrow(PhotoError)
  })
})

describe('isPublicAddress', () => {
  it.each(['93.184.216.34', '1.1.1.1', '172.32.0.1', '2606:4700::1111', '2a01:4f8::1'])('%s is', (ip) =>
    expect(isPublicAddress(ip)).toBe(true)
  )
  it.each([
    '0.0.0.0',
    '10.1.2.3',
    '100.64.0.1',
    '127.0.0.1',
    '169.254.169.254',
    '172.16.0.1',
    '172.31.255.255',
    '192.168.178.1',
    '198.18.0.1',
    '224.0.0.1',
    '255.255.255.255',
    '::',
    '::1',
    '::ffff:127.0.0.1',
    '::ffff:7f00:1',
    '64:ff9b::7f00:1',
    'fc00::1',
    'fd12:3456::1',
    'fe80::1',
    'ff02::1',
    '2001::1',
    '2001:db8::1',
    '2002:7f00:1::',
    'nonsense'
  ])('%s is not', (ip) => expect(isPublicAddress(ip)).toBe(false))
})

describe('publicLookup', () => {
  const ask = (found: LookupAddress[], options: object = { all: true }): Promise<unknown> =>
    new Promise((resolve) =>
      publicLookup((_h, _o, done) => done(null, found))('cdn.example.com', options, (e, a) => resolve(e ?? a))
    )

  it('hands on the public addresses, all or one', async () => {
    const found = [
      { address: '2606:4700::1111', family: 6 },
      { address: '1.1.1.1', family: 4 }
    ]
    expect(await ask(found)).toEqual(found)
    expect(await ask(found, { family: 4 })).toBe('1.1.1.1')
  })

  it('refuses a name with one private address among public ones', async () => {
    const e = await ask([
      { address: '1.1.1.1', family: 4 },
      { address: '192.168.0.1', family: 4 }
    ])
    expect((e as Error).message).toBe('cdn.example.com leads into a private network, so it is not asked.')
  })

  it('refuses a name nothing answers for', async () => {
    expect(await ask([])).toBeInstanceOf(PhotoError)
  })
})
