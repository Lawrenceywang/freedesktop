// Keep addresses local to this analysis. Diagnostics expose only candidate
// families and whether comparable STUN observations agree.
function iceLiteral(value) {
  if (typeof value !== 'string') return ''
  const ip = value.toLowerCase().replace(/^\[(.*)\]$/, '$1')
  if (ip.includes(':') && /^[\da-f:.]+$/.test(ip)) {
    let canonical
    try { canonical = new URL('http://[' + ip + ']/').hostname.slice(1, -1) } catch { return '' }
    const mapped = canonical.match(/^::ffff:([\da-f]+):([\da-f]+)$/)
    if (!mapped) return canonical === '::' ? '' : canonical
    const [hi, lo] = mapped.slice(1).map(v => parseInt(v, 16))
    return iceLiteral([hi >> 8, hi & 255, lo >> 8, lo & 255].join('.'))
  }
  const octets = ip.split('.')
  if (octets.length !== 4 || octets.some(n => !/^(0|[1-9]\d{0,2})$/.test(n) || +n > 255)) return ''
  return ip === '0.0.0.0' ? '' : ip
}

function iceUnicast(ip) {
  if (!ip) return false
  if (ip.includes(':')) return ip !== '::1' && !/^(fe[89ab]|ff)/.test(ip)
  const [a, b] = ip.split('.').map(Number)
  return a > 0 && a < 224 && a !== 127 && !(a === 169 && b === 254)
}

function icePort(number) {
  return /^\d{1,5}$/.test(number) && +number > 0 && +number <= 65535 ? +number : 0
}

function stunTarget(url) {
  const parts = /^stun(s?):(\[[\da-f:.]+\]|[a-z0-9._-]+)(?::(\d+))?(?:\?transport=(?:udp|tcp))?$/i.exec(url || '')
  if (!parts) return ''
  const host = parts[2].toLowerCase().replace(/\.$/, '')
  const port = icePort(parts[3] || (parts[1] ? 5349 : 3478))
  const name = host.startsWith('[') ? iceLiteral(host) : host
  return name && port ? name + '/' + port : ''
}

function iceProfile(sdp, candidates = []) {
  const profile = { v4: false, v6: false, mapped: false, mapping: 'unknown' }
  const bases = new Map()
  function observe(c) {
    const line = typeof c.candidate === 'string' ? c.candidate.trim().replace(/^a=/, '') : ''
    const fields = /^candidate:/i.test(line) ? line.split(/\s+/) : []
    const type = c.type || (fields[6] === 'typ' && fields[7])
    if (!['host', 'srflx', 'prflx'].includes(type)) return
    const address = iceLiteral(c.address ?? fields[4])
    const port = icePort(c.port ?? fields[5])
    if (!iceUnicast(address) || !port) return
    if (!address.includes(':')) profile.v4 = true
    // Only global IPv6 candidates are useful for this WAN diagnostic.
    else if (/^[23][\da-f]{3}:/.test(address)) profile.v6 = true
    if (type !== 'srflx') return
    profile.mapped = true

    // SDP alone omits the STUN destination. A foundation, mid or number of
    // candidates cannot establish that two different destinations were used.
    const target = stunTarget(c.url)
    if (!target) return
    const ext = key => {
      const index = fields.indexOf(key, 8)
      return index >= 0 ? fields[index + 1] : undefined
    }
    const base = iceLiteral(c.relatedAddress ?? ext('raddr'))
    const localPort = icePort(c.relatedPort ?? ext('rport'))
    const protocol = (c.protocol || fields[2] || '').toLowerCase()
    const component = String(c.component ?? fields[1]).replace(/^rtp$/, '1').replace(/^rtcp$/, '2')
    if (!iceUnicast(base) || !localPort || base.includes(':') !== address.includes(':') ||
        !['1', '2'].includes(component) || !['udp', 'tcp'].includes(protocol)) return
    const key = [base, localPort, component, protocol, c.usernameFragment || ext('ufrag') || ''].join('/')
    if (!bases.has(key)) bases.set(key, new Map())
    const targets = bases.get(key)
    const endpoint = address + '/' + port
    // Ambiguous repeated observations of a single target cannot be used.
    if (!targets.has(target)) targets.set(target, endpoint)
    else if (targets.get(target) !== endpoint) targets.set(target, null)
  }
  const lines = typeof sdp === 'string' ? sdp.split(/\r?\n/) : []
  for (const line of lines) {
    if (/^(a=)?candidate:/i.test(line)) observe({ candidate: line })
    const hint = /^a=x-fd-map:(varied|stable|unknown)$/.exec(line)
    if (hint) profile.mapping = hint[1]
  }
  for (const candidate of candidates) if (candidate) observe(candidate)
  for (const targets of bases.values()) {
    const mapped = [...targets.values()].filter(Boolean)
    if (mapped.length < 2) continue
    if (new Set(mapped).size > 1) profile.mapping = 'varied'
    else if (profile.mapping === 'unknown') profile.mapping = 'stable'
  }
  return profile
}

// Some browsers report the responding STUN server only through getStats().
// Use only local candidates for this single BUNDLE transport with RTCP mux.
function statsProfile(report) {
  const observations = []
  for (const item of report.values()) {
    if (item.type !== 'local-candidate' || item.candidateType !== 'srflx') continue
    observations.push({ ...item, address: item.address || item.ip, type: 'srflx', component: item.component ?? 1 })
  }
  return iceProfile('', observations)
}

function iceSummary(local, remote) {
  const description = side => {
    if (side.mapping === 'varied') return '映射随目标变化'
    if (side.mapping === 'stable') return '多点映射一致'
    return side.mapped ? '已获映射，变化未知' : '未见映射'
  }
  const v6 = local.v6 && remote.v6 ? '两端均有 IPv6 候选' :
    local.v6 ? '仅浏览器有 IPv6 候选' : remote.v6 ? '仅 Linux 有 IPv6 候选' : '两端未见 IPv6 候选'
  return '浏览器' + description(local) + '，Linux ' + description(remote) + '。' + v6 + '。'
}
