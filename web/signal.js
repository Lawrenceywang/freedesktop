// Hosted rooms are registered with a host token. Public mailboxes also depend on the password.
const PIPE_BASE = 'https://ppng.io/'
const utf8 = new TextEncoder()
const text = new TextDecoder()
const hex = bytes => Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
const binary = str => Uint8Array.from(atob(str), c => c.charCodeAt(0))

async function transform(bytes, Stream) {
  const stream = new Blob([bytes]).stream().pipeThrough(new Stream('deflate'))
  return new Uint8Array(await new Response(stream).arrayBuffer())
}

async function seal(id, sdp) {
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const data = JSON.stringify({ sid: id.sid, t: Math.floor(Date.now() / 1000), data: sdp })
  const cipher = await crypto.subtle.encrypt({
    name: 'AES-GCM', iv, additionalData: utf8.encode('offer')
  }, id.key, await transform(utf8.encode(data), CompressionStream))
  return btoa(String.fromCharCode(...iv, ...new Uint8Array(cipher)))
}

async function unseal(id, wire, direction) {
  const raw = binary(wire)
  const plain = await crypto.subtle.decrypt({
    name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: utf8.encode(direction)
  }, id.key, raw.slice(12))
  const obj = JSON.parse(text.decode(await transform(plain, DecompressionStream)))
  if (obj.sid !== id.sid || !(Math.abs(Date.now() / 1000 - obj.t) < 90)) {
    throw Error('会话已过期，请检查两端时间并重连。')
  }
  return obj.data
}

function connectionError(error, stage) {
  if (error?.name === 'AbortError' || error?.name === 'TimeoutError') {
    return stage + '超时，请检查手机网络并重试。'
  }
  if (error instanceof TypeError) return stage + '中断，请检查网络并重试。'
  return error?.message || stage + '失败，请重试。'
}

async function request(url, signal, body) {
  const response = await fetch(url, {
    method: body ? 'POST' : 'GET', body, signal,
    credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer'
  })
  if (!response.ok) {
    if ([404, 409].includes(response.status)) {
      const err = Error('未找到空闲主机，请检查用户名和 Linux 共享状态。')
      err.offline = true
      throw err
    }
    throw Error('信令服务返回 HTTP ' + response.status)
  }
  const reader = response.body.getReader()
  let result = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return result
    if (result.length + value.byteLength > 98304) {
      await reader.cancel()
      throw Error('信令响应过长。')
    }
    result += text.decode(value)
  }
}

async function roundTrip(id, signal, kind, body = '') {
  const wire = kind + id.sid + body
  if (id.hosted) {
    // Each response completes a poll. Give the host time to open its next one.
    for (let attempt = 0; ; attempt++) {
      try {
        const response = await request('/api/offer/' + id.room, signal, wire)
        return JSON.parse(response).answer
      } catch (error) {
        if (signal.aborted || !error.offline || attempt >= 5) throw error
        await new Promise(resolve => setTimeout(resolve, 80 * (attempt + 1)))
      }
    }
  }
  const pipe = PIPE_BASE + 'fd-remote2-'
  // The reply URL is unique to this exchange. Start listening immediately
  // instead of making the host wait for a second mobile HTTP round trip.
  if (signal.aborted) throw new DOMException('已取消', 'AbortError')
  const pair = new AbortController()
  const cancel = () => pair.abort()
  signal.addEventListener('abort', cancel, { once: true })
  try {
    const [, reply] = await Promise.all([
      request(pipe + id.room, pair.signal, wire).then(receipt => {
        if (!receipt.includes('Sent successfully')) throw Error('请检查用户名和主机状态。')
      }),
      request(pipe + kind + '-' + id.sid, pair.signal)
    ])
    return reply
  } finally {
    signal.removeEventListener('abort', cancel)
    pair.abort()
  }
}

async function findRoom(username, password) {
  const name = utf8.encode('freedesktop/v2/' + username.toLowerCase())
  const hosted = document.documentElement.dataset.signaling === 'hosted'
  let room
  if (hosted) {
    room = hex(await crypto.subtle.digest('SHA-256', name)).slice(0, 40)
  } else {
    const secret = await crypto.subtle.importKey('raw', utf8.encode(password), 'PBKDF2', false, ['deriveBits'])
    room = hex(await crypto.subtle.deriveBits({
      name: 'PBKDF2', salt: name, iterations: 600000, hash: 'SHA-256'
    }, secret, 160))
  }
  return { hosted, room }
}

class LoginExpired extends Error {}

async function login(username, password, signal, resume, expectedHost) {
  const { hosted, room } = resume || await findRoom(username, password)
  const id = { hosted, room, sid: hex(crypto.getRandomValues(new Uint8Array(16))) }
  const hello = await roundTrip(id, signal, 'H')
  if (hello === 'B') throw new LoginExpired('尝试过于频繁，请一分钟后重试。')
  if (!hello.startsWith('P')) throw Error('主机未就绪。')
  const bytes = binary(hello.slice(1))
  id.hostKey = hex(await crypto.subtle.digest('SHA-256', bytes.slice(16)))
  if ((resume && resume.hostKey !== id.hostKey) || (expectedHost && expectedHost !== id.hostKey)) {
    throw new LoginExpired('主机已重新启动共享，请重新登录。')
  }
  const publicKey = await crypto.subtle.importKey('spki', bytes.slice(16),
    { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['encrypt'])
  const payload = new Uint8Array(resume ? 80 : 54)
  payload.set(bytes.slice(0, 16))
  payload.set(resume ? binary(resume.ticket) : utf8.encode(password), 16)
  crypto.getRandomValues(payload.subarray(-32))
  id.key = await crypto.subtle.importKey('raw', payload.subarray(-32), 'AES-GCM', false, ['encrypt', 'decrypt'])
  const box = await crypto.subtle.encrypt({ name: 'RSA-OAEP', label: utf8.encode(id.sid) }, publicKey, payload)
  payload.fill(0)
  const result = await roundTrip(id, signal, 'L', btoa(String.fromCharCode(...new Uint8Array(box))))
  if (result === 'B') throw Error('密码错误次数过多，请一分钟后重试。')
  if (!result.startsWith('A')) throw new LoginExpired(resume ? '连接已失效，请重新登录。' : '密码错误或登录已过期。')
  id.ice = await unseal(id, result.slice(1), 'ice')
  return id
}

async function exchange(id, signal, sdp) {
  const answer = await roundTrip(id, signal, 'O', await seal(id, sdp))
  if (!answer.startsWith('S')) throw Error('会话已过期，请重新连接。')
  return unseal(id, answer.slice(1), 'answer')
}
