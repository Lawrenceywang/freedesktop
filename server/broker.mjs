// One waiting host per room. Offers and answers are opaque encrypted envelopes.
// An active WebRTC session has no dependency on these HTTP connections.
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { pathToFileURL } from 'node:url'

function send(res, code, value) {
  res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
  res.end(JSON.stringify(value))
}

function authorized(req, secret) {
  const value = Buffer.from(req.headers.authorization || '')
  const expected = Buffer.from('Bearer ' + secret)
  return value.length === expected.length && timingSafeEqual(value, expected)
}

// Coturn REST credentials are issued only while a host is actually listening.
function ice(config) {
  if (!config.turnSecret) return []
  const username = Math.floor(Date.now() / 1000 + 86400) + ':' + randomBytes(12).toString('hex')
  const credential = createHmac('sha1', config.turnSecret).update(username).digest('base64')
  return [{ urls: config.turnUrls, username, credential }]
}

async function envelope(req) {
  let body = ''
  for await (const chunk of req) {
    body += chunk.toString('ascii')
    if (body.length > 65536) return
  }
  if (/^[A-Za-z0-9+/=]{1,65536}$/.test(body)) return body
}

export function broker(config) {
  if (!config.token || config.token.length < 32) throw Error('Set FD_HOST_TOKEN (32+ characters)')
  if (config.turnSecret && !config.turnUrls?.length) throw Error('Set FD_TURN_URLS')
  const html = readFileSync(new URL('../docs/index.html', import.meta.url), 'utf8')
    .replace('data-signaling="public"', 'data-signaling="hosted"')
  const waiting = new Map()
  const replies = new Map()

  function hold(map, id, res, timeoutCode) {
    const drop = () => {
      clearTimeout(timer)
      if (map.get(id) === res) map.delete(id)
    }
    const timer = setTimeout(() => {
      drop()
      send(res, timeoutCode)
    }, 25000)
    res.once('close', drop)
    map.set(id, res)
  }

  async function route(req, res) {
    res.setHeader('Referrer-Policy', 'no-referrer')
    res.setHeader('X-Content-Type-Options', 'nosniff')
    if (req.method === 'GET' && req.url === '/') {
      res.writeHead(200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Security-Policy': "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        'Cache-Control': 'no-cache'
      })
      return res.end(html)
    }
    const match = /^\/api\/(wait|offer|answer)\/([a-f0-9]{40})$/.exec(req.url.replace(/\?direct=1$/, ''))
    if (!match) return send(res, 404)
    const [, action, id] = match
    if ((action === 'wait' || action === 'answer') && !authorized(req, config.token)) {
      return send(res, 403)
    }
    if (action === 'wait' && req.method === 'GET') {
      if (waiting.has(id)) return send(res, 409)
      res.direct = req.url.endsWith('?direct=1')
      return hold(waiting, id, res, 204)
    }
    if (req.method !== 'POST') return send(res, 405)
    if (action === 'offer') {
      const host = waiting.get(id)
      if (!host) return send(res, 404)
      const offer = await envelope(req)
      if (!offer || !/^[HLO][0-9a-f]{32}/.test(offer)) return send(res, 400)
      if (waiting.get(id) !== host) return send(res, 409)
      const ticket = randomBytes(20).toString('hex')
      waiting.delete(id)
      hold(replies, ticket, res, 504)
      return send(host, 200, { ticket, offer, ice: host.direct || offer[0] === 'H' ? [] : ice(config) })
    }
    if (action === 'answer') {
      const answer = await envelope(req)
      if (!answer) return send(res, 400)
      const client = replies.get(id)
      if (!client) return send(res, 410)
      replies.delete(id)
      send(client, 200, { answer })
      return send(res, 204)
    }
    send(res, 405)
  }

  return createServer({ requestTimeout: 10000, headersTimeout: 8000 }, (req, res) => {
    route(req, res).catch(() => { if (!res.headersSent) send(res, 400) })
  })
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const env = process.env
  const server = broker({
    token: env.FD_HOST_TOKEN,
    turnSecret: env.FD_TURN_SECRET,
    turnUrls: env.FD_TURN_URLS?.split(',').map(s => s.trim()).filter(Boolean)
  })
  server.listen(Number(env.PORT || 8080), env.BIND || '127.0.0.1', () => {
    console.log('Listening on', server.address().port)
  })
}
