// Pure, offline coverage of the same plain scripts used by the controller.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const elements = {}
const context = { URL, $: name => elements[name] ??= {} }
for (const file of ['ice', 'stats']) {
  runInNewContext(readFileSync(new URL('./web/' + file + '.js', import.meta.url), 'utf8'), context)
}
const { iceProfile, iceSummary, describeRoute } = context
const sdp = [
  'a=candidate:1 1 udp 123 a2b.local 51000 typ host',
  'a=candidate:2 1 udp 124 192.168.0.1 51000 typ host',
  'a=candidate:3 1 udp 120 203.0.113.2 64000 typ srflx raddr 192.168.0.1 rport 51000',
  'a=candidate:4 1 udp 120 203.0.113.2 64001 typ srflx raddr 192.168.0.1 rport 51000'
].join('\r\n')
const local = iceProfile(sdp + '\r\n' + sdp)
assert.deepEqual({ ...local }, { v4: true, v6: false, mapped: true, mapping: 'unknown' })
for (const mapping of ['stable', 'varied', 'unknown']) {
  assert.equal(iceProfile(sdp + '\r\na=x-fd-map:' + mapping + '\r\n').mapping, mapping)
}
const a = {
  type: 'srflx', address: '203.0.113.2', port: 64000, protocol: 'udp', component: 'rtp',
  relatedAddress: '192.168.0.1', relatedPort: 51000, url: 'stun:a.example'
}
const b = { ...a, component: 1, protocol: 'UDP', url: 'stun:b.example' }
const changed = { ...b, port: 64001 }
const report = [a, changed].map(c => ({ ...c, type: 'local-candidate', candidateType: 'srflx' }))
assert.equal(context.statsProfile(report).mapping, 'varied')
assert.equal(context.statsProfile([report[0], { ...report[1], type: 'remote-candidate' }]).mapping, 'unknown')
assert.equal(context.statsProfile(report.map(c => ({ ...c, relatedPort: 0 }))).mapping, 'unknown')
const mapping = (...candidates) => iceProfile('', candidates).mapping
assert.equal(mapping(a, b), 'stable')
assert.equal(mapping(a, changed), 'varied')
assert.equal(mapping(a, { ...b, address: '203.0.113.4' }), 'varied')
assert.equal(mapping(a, { ...a, sdpMid: '1' }), 'unknown')
assert.equal(mapping(a, b, changed), 'unknown')
assert.equal(mapping(a, { candidate: sdp.split('\r\n').at(-1), url: b.url }), 'varied')
for (const difference of [
  { relatedAddress: '192.168.0.2' }, { relatedPort: 51001 }, { protocol: 'tcp' },
  { component: 'rtcp' }, { usernameFragment: 'another-ice-generation' },
  { url: 'STUN:A.EXAMPLE.:3478?transport=udp' }, { url: 'turn:relay.example' }
]) assert.equal(mapping(a, { ...changed, ...difference }), 'unknown')
for (const missing of [
  { relatedAddress: '0.0.0.0' }, { relatedAddress: 'redacted.local' }, { relatedPort: 0 },
  { relatedPort: null }, { relatedAddress: undefined }, { protocol: null },
  { component: null }, { url: undefined }, { address: '0.0.0.0' }, { port: 0 }
]) assert.equal(mapping({ ...a, ...missing }, { ...changed, ...missing }), 'unknown')

const remote = iceProfile('a=candidate:6 1 udp 111 2001:db8::1 3000 typ host\r\na=x-fd-map:varied')
assert.ok(remote.v6)
for (const address of ['::1', '::', 'fe80::1', 'fd00::2', 'ff05::1', 'example.local', '::ffff:192.168.2.1']) {
  assert.equal(iceProfile('a=candidate:1 1 udp 111 ' + address + ' 3000 typ host').v6, false)
}
assert.equal(iceProfile('a=candidate:1 1 udp 111 2001:db8::1 3000 typ relay').v6, false)
const summary = iceSummary(local, remote)
assert.match(summary, /映射随目标变化/)
assert.match(summary, /仅 Linux 有 IPv6/)
assert.doesNotMatch(summary, /203\.0\.|2001:|192\.168|\.local|64001/)

function route(local, remote) {
  const report = new Map([
    ['transport', { type: 'transport', selectedCandidatePairId: 'used' }],
    ['unused', { type: 'candidate-pair', state: 'succeeded', localCandidateId: 'turn' }],
    ['turn', { candidateType: 'relay' }],
    ['used', { type: 'candidate-pair', localCandidateId: 'a', remoteCandidateId: 'b' }],
    ['a', local], ['b', remote]
  ])
  describeRoute(report)
  assert.equal(elements.route.textContent, elements.path.textContent)
  return elements.route.textContent
}
assert.match(route({ address: 'pc.local' }, { ip: '2001:db8::4' }), /直连.*IPv6/)
assert.match(route({ address: '192.168.1.1' }, { address: '::ffff:192.168.1.2' }), /直连.*IPv4/)
assert.equal(route({}, {}), '直连')
assert.equal(route({ address: '192.168.1.1' }, { address: '2001:db8::4' }), '直连')
assert.equal(route({ address: '2001:db8::1' }, { candidateType: 'relay', relayProtocol: 'tcp' }), 'TURN TCP')
console.log('PASS ICE diagnostics, redaction, selected route')
