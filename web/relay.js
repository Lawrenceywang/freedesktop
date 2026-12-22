// One long downstream GET, independent short POSTs upstream. Each direction
// has its own key and sequence space, including empty video updates.
async function relayDirection(bytes, name, usage) {
  const [key, digest] = await Promise.all([
    crypto.subtle.importKey('raw', bytes, 'AES-GCM', false, [usage]),
    crypto.subtle.digest('SHA-256', bytes)
  ])
  const additionalData = utf8.encode('fd3/' + name)
  return {
    key,
    url: PIPE_BASE + 'fd3-' + hex(digest),
    params(sequence) {
      const iv = new Uint8Array(12)
      const view = new DataView(iv.buffer)
      view.setUint32(4, Math.floor(sequence / 0x100000000))
      view.setUint32(8, sequence)
      return { name: 'AES-GCM', iv, additionalData }
    }
  }
}

class RelayClosed extends Error {}

// Read exactly one field even if HTTP chunks split the length or contain
// several frames. Never concatenate an unbounded backlog of compressed data.
function relayReader(reader, progress) {
  let chunk = new Uint8Array(0)
  return async length => {
    const result = new Uint8Array(length)
    let written = 0
    while (written < length) {
      if (!chunk.length) {
        const next = await reader.read()
        if (next.done) throw new RelayClosed('中继视频流已结束。')
        chunk = next.value
        progress()
        continue
      }
      const n = Math.min(chunk.length, length - written)
      result.set(chunk.subarray(0, n), written)
      chunk = chunk.subarray(n)
      written += n
    }
    return result
  }
}

async function relayImage(bytes) {
  const blob = new Blob([bytes], { type: 'image/jpeg' })
  if (typeof createImageBitmap === 'function') {
    try { return await createImageBitmap(blob) } catch { /* Older Safari */ }
  }
  const url = URL.createObjectURL(blob)
  try {
    const image = new Image()
    await new Promise((resolve, reject) => {
      image.onload = resolve
      image.onerror = () => reject(Error('无法解码中继画面。'))
      image.src = url
    })
    return image
  } finally {
    URL.revokeObjectURL(url)
  }
}

async function runRelay(s, secret, receive) {
  if (secret.byteLength !== 64) throw Error('中继参数无效。')
  const [up, down] = await Promise.all([
    relayDirection(secret.subarray(0, 32), 'control', 'encrypt'),
    relayDirection(secret.subarray(32), 'video', 'decrypt')
  ])
  const transport = new AbortController()
  const { signal } = transport
  const opts = { signal, credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer' }
  const current = () => s === active && !signal.aborted && !s.cancel.signal.aborted
  function check() {
    if (!current()) throw new DOMException('连接已取消', 'AbortError')
  }
  check()
  let fail
  const failed = new Promise((_, reject) => { fail = reject })
  const abort = () => fail(new DOMException('连接已取消', 'AbortError'))
  s.cancel.signal.addEventListener('abort', abort, { once: true })

  let nextPost = 0, inFlight = 0, buffered = 0, lastDrawn = -1, lastAck = -1, ackTimer, ackDue = false
  const queue = []
  const uploads = new Set()
  const transfers = new Map()
  let applied = -1

  function confirm(index) {
    if (!Number.isSafeInteger(index) || index <= applied || index >= nextPost) return
    applied = index
    s.relayReplyAt = performance.now()
    // The authenticated host response is enough. A missing HTTP receipt
    // must not occupy an upload slot or cause another POST to the same URI.
    for (const [seq, transfer] of transfers) {
      if (seq <= index) transfer.abort()
    }
  }

  const channel = s.channel = {
    readyState: 'connecting',
    get bufferedAmount() { return buffered },
    send(message) {
      if (!current() || channel.readyState !== 'open') return
      const event = JSON.parse(message)
      const move = event[0] === 'mouse' && event[3] === 'move'
      if (move && queue[queue.length - 1]?.move) buffered -= queue.pop().size
      const size = utf8.encode(message).length + 1
      if (queue.length >= 256 || buffered + size > 65536 || size > 3000) {
        if (!move) fail(Error('中继控制通道已阻塞。'))
        return
      }
      queue.push({ event, size, move })
      buffered += size
      // Coalesce commands from a single tap, key press or UI update.
      queueMicrotask(flush)
    }
  }

  async function deliver(index, body) {
    // The host consumes each numbered endpoint once. Reuse the same sealed
    // bytes on a transient transport error, never a new input sequence.
    // The Linux end can still be waiting up to eight seconds for ICE when
    // the browser has already fallen back. Keep the first rendezvous alive.
    const waits = index === 0 ? [16000, 5000, 2000] : [7000, 5000, 3500]
    for (const [attempt, wait] of waits.entries()) {
      check()
      if (applied >= index) return
      const transfer = new AbortController()
      transfers.set(index, transfer)
      const cancel = () => transfer.abort()
      signal.addEventListener('abort', cancel, { once: true })
      const timeout = setTimeout(cancel, wait)
      try {
        const receipt = await request(up.url + '-' + index, transfer.signal, body)
        if (receipt.includes('Sent successfully')) return
        throw Error('中继未能送达控制请求。')
      } catch (error) {
        check()
        if (applied >= index) return
        if (attempt === waits.length - 1 || s.leaving) {
          throw Error(connectionError(error, index === 0 ? '中继握手' : '中继控制请求'))
        }
        await new Promise(resolve => setTimeout(resolve, 300 * (attempt + 1)))
      } finally {
        transfers.delete(index)
        clearTimeout(timeout)
        signal.removeEventListener('abort', cancel)
      }
    }
  }

  async function post(batch, size) {
    const index = nextPost++
    inFlight++
    try {
      const plain = utf8.encode(JSON.stringify(batch))
      const sealed = await crypto.subtle.encrypt(up.params(index), up.key, plain)
      check()
      const body = btoa(String.fromCharCode(...new Uint8Array(sealed)))
      await deliver(index, body)
    } catch (error) {
      fail(error)
      return
    } finally {
      inFlight--
      buffered -= size
    }
    flush()
  }

  function flush(ackOnly = false) {
    if (ackOnly) ackDue = true
    if (s.leaving || !current() || lastDrawn < 0 || inFlight >= 2 || (!queue.length && !ackDue)) return
    // The first command the host sees after hello must confirm a full frame.
    ackDue = false
    if (!queue.length && lastAck === lastDrawn) {
      ackTimer = setTimeout(() => flush(true), 500)
      return
    }
    lastAck = lastDrawn
    const batch = [['ack', lastDrawn]]
    let size = 0
    while (queue.length && batch.length < 32 && size + queue[0].size <= 3000) {
      const item = queue.shift()
      size += item.size
      batch.push(item.event)
    }
    const upload = post(batch, size)
    uploads.add(upload)
    upload.finally(() => uploads.delete(upload))
    clearTimeout(ackTimer)
    ackTimer = setTimeout(() => flush(true), 500)
  }

  s.closeRelay = async () => {
    clearTimeout(ackTimer)
    queue.length = 0
    // Complete already numbered requests before sending the final command.
    await Promise.allSettled(uploads)
    if (current()) await post([['bye']], 0)
  }

  async function download() {
    const response = await fetch(down.url, opts)
    if (!response.ok || !response.body) throw Error('中继视频请求失败，HTTP ' + response.status)
    status('加密中继已接通，正在接收首帧…')
    const read = relayReader(response.body.getReader(), () => { s.lastRelayBytes = performance.now() })
    const canvas = $('relayScreen')
    const context = canvas.getContext('2d', { alpha: false })
    const pending = []
    for (let index = 0; ; index++) {
      check()
      const length = new DataView((await read(4)).buffer).getUint32(0)
      if (length < 18 || length > 8 * 1024 * 1024) throw Error('中继视频包过长或不完整。')
      const data = await crypto.subtle.decrypt(down.params(index), down.key, await read(length))
      check()
      const size = new DataView(data).getUint16(0)
      if (size + 2 > data.byteLength) throw Error('中继画面信息不完整。')
      const [w, h, x, y, events, confirmed] = JSON.parse(text.decode(new Uint8Array(data, 2, size)))
      if (![w, h, x, y].every(Number.isInteger) || w < 1 || h < 1 || w > 8192 || h > 8192 ||
          w * h > 16777216 || x < 0 || y < 0 || !Array.isArray(events) ||
          events.length + pending.length > 256 || !events.every(Array.isArray)) {
        throw Error('中继画面信息无效。')
      }
      // Even older hosts start their authenticated download only after
      // consuming hello. More recent hosts echo the last processed batch.
      confirm(0)
      confirm(confirmed)
      pending.push(...events)
      const jpeg = new Uint8Array(data, size + 2)
      const initial = lastDrawn < 0
      if (jpeg.length) {
        const image = await relayImage(jpeg)
        try {
          check()
          const resize = canvas.width !== w || canvas.height !== h
          if (x + image.width > w || y + image.height > h ||
              ((initial || resize) && (x || y || image.width !== w || image.height !== h))) {
            throw Error('中继画面尺寸不匹配。')
          }
          if (resize) { canvas.width = w; canvas.height = h }
          context.drawImage(image, x, y)
          s.relayFrames++
          lastDrawn = index
          if (initial) {
            // A decoded picture proves downstream delivery only. Wait for
            // Linux to acknowledge the return path before enabling input.
            status('已收到画面，正在确认操作通道…')
            flush(true)
          }
          if (resize && s.opened) fit()
        } finally {
          image.close?.()
        }
      } else {
        if (initial) continue
        lastDrawn = index
      }
      s.lastRelayFrame = performance.now()
      if (!s.opened) {
        const i = pending.findIndex(event => event[0] === 'resume' && typeof event[1] === 'string' && event[1])
        if (i < 0) continue
        receive(pending.splice(i, 1)[0])
        check()
        channel.readyState = 'open'
        opened(s)
        check()
        fit()
      }
      for (const event of pending) {
        check()
        receive(event)
      }
      pending.length = 0
    }
  }

  s.relayFrames = 0
  try {
    post([['hello', 1]], 0)
    await Promise.race([download(), failed])
  } finally {
    channel.readyState = 'closed'
    s.closeRelay = null
    clearTimeout(ackTimer)
    s.cancel.signal.removeEventListener('abort', abort)
    transport.abort()
  }
}
