/**
 * Where a product photo may be fetched from. The addresses come from a product list, so from whoever wrote it: one
 * could name this computer, a router or a company's internal server, and the app would ask there from inside the
 * network. So an address is https on the standard port, with a host name and no login, on a server the person
 * agreed to by name — and that name has to lead to the public internet. The check happens where the name is looked
 * up for the connection itself, so a name that answers differently the second time gains nothing.
 */
import { lookup as dnsLookup, type LookupAddress } from 'node:dns'
import { BlockList, isIP, isIPv4, type LookupFunction } from 'node:net'

export const MAX_ADDRESS = 2048

/** Why a photo could not be fetched, in words for the person. */
export class PhotoError extends Error {}

/** The address as it will be asked, or a PhotoError that says why it is not. */
export function checkAddress(address: string, hosts: ReadonlySet<string>): URL {
  if (address.length > MAX_ADDRESS) throw new PhotoError('The address is too long.')
  let url: URL
  try {
    url = new URL(address)
  } catch {
    throw new PhotoError('This is not a web address.')
  }
  if (url.protocol !== 'https:') throw new PhotoError('Only https addresses are fetched.')
  if (url.username || url.password) throw new PhotoError('The address holds a login, so it is not fetched.')
  if (url.port) throw new PhotoError('The address names a port of its own, so it is not fetched.')
  // `URL` has already written 0x7f.1 and 2130706433 as 127.0.0.1.
  if (isIP(url.hostname.replace(/^\[|\]$/g, '')))
    throw new PhotoError('The address names no server by name, so it is not fetched.')
  if (!hosts.has(url.hostname))
    throw new PhotoError(`${url.hostname} is not one of the servers you agreed to.`)
  return url
}

/** The IPv4 ranges that are no public server (IANA special-purpose registry), and multicast and reserved space. */
const NOT_PUBLIC_V4 = new BlockList()
for (const [net, bits] of [
  ['0.0.0.0', 8],
  ['10.0.0.0', 8],
  ['100.64.0.0', 10],
  ['127.0.0.0', 8],
  ['169.254.0.0', 16],
  ['172.16.0.0', 12],
  ['192.0.0.0', 24],
  ['192.0.2.0', 24],
  ['192.88.99.0', 24],
  ['192.168.0.0', 16],
  ['198.18.0.0', 15],
  ['198.51.100.0', 24],
  ['203.0.113.0', 24],
  ['224.0.0.0', 3]
] as const)
  NOT_PUBLIC_V4.addSubnet(net, bits, 'ipv4')

/** Global unicast is the one range of IPv6 with public servers; the ranges below are the exceptions inside it that
 *  stand for something else (protocol assignments and tunnels, 6to4, documentation). */
const PUBLIC_V6 = new BlockList()
PUBLIC_V6.addSubnet('2000::', 3, 'ipv6')
const NOT_PUBLIC_V6 = new BlockList()
for (const [net, bits] of [
  ['2001::', 23],
  ['2001:db8::', 32],
  ['2002::', 16],
  ['3fff::', 20]
] as const)
  NOT_PUBLIC_V6.addSubnet(net, bits, 'ipv6')

export function isPublicAddress(ip: string): boolean {
  if (isIPv4(ip)) return !NOT_PUBLIC_V4.check(ip, 'ipv4')
  return isIP(ip) === 6 && PUBLIC_V6.check(ip, 'ipv6') && !NOT_PUBLIC_V6.check(ip, 'ipv6')
}

type Resolve = (
  host: string,
  options: { all: true },
  done: (error: NodeJS.ErrnoException | null, found: LookupAddress[]) => void
) => void

/** The name lookup of a photo's connection: what it answers is what is connected to. One private address among the
 *  answers refuses the name altogether. */
export function publicLookup(resolve: Resolve = dnsLookup): LookupFunction {
  return (host, options, callback) => {
    resolve(host, { all: true }, (error, found) => {
      const refuse = (e: Error): void => callback(e as NodeJS.ErrnoException, '', 0)
      if (error) return refuse(new PhotoError(`${host} was not found.`))
      if (!found.length || !found.every((a) => isPublicAddress(a.address)))
        return refuse(new PhotoError(`${host} leads into a private network, so it is not asked.`))
      const wanted = found.filter((a) => !options.family || a.family === Number(options.family))
      if (!wanted.length) return refuse(new PhotoError(`${host} was not found.`))
      if (options.all) return callback(null, wanted)
      callback(null, wanted[0].address, wanted[0].family)
    })
  }
}
