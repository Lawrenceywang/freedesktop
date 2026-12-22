function gather(pc, signal, timeout) {
  return new Promise(resolve => {
    const finish = () => {
      clearTimeout(timer)
      pc.removeEventListener('icegatheringstatechange', check)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    const check = () => { if (pc.iceGatheringState === 'complete' || signal.aborted) finish() }
    const timer = setTimeout(finish, timeout)
    signal.addEventListener('abort', finish)
    pc.addEventListener('icegatheringstatechange', check)
    check()
  })
}

// Some receivers list level 3.1 as the default even when the decoder
// supports larger frames. Signal only capabilities confirmed by the browser.
async function decoderLevel() {
  for (const [level, width, height, framerate, bitrate] of [
    ['32', 2560, 1440, 30, 18000000], ['2a', 1920, 1080, 60, 12000000],
    ['28', 1920, 1080, 30, 12000000], ['20', 1280, 720, 60, 6000000]
  ]) {
    try {
      const contentType = 'video/H264;profile-level-id=42e0' + level + ';packetization-mode=1'
      const info = await navigator.mediaCapabilities.decodingInfo({
        type: 'webrtc', video: { contentType, width, height, framerate, bitrate }
      })
      if (info.supported) return level
    } catch {
      if (video.canPlayType('video/mp4; codecs="avc1.42E0' + level + '"')) return level
    }
  }
  return '1f'
}

function offerWithLevel(sdp, level) {
  return sdp.replace(/^a=fmtp:\d+ [^\r\n]+/gm, line => {
    const match = line.match(/profile-level-id=42([0-9a-f]{2})([0-9a-f]{2})/i)
    if (!match || !line.includes('level-asymmetry-allowed=1') || line.includes('max-recv-level=') ||
        parseInt(match[2], 16) >= parseInt(level, 16)) return line
    return line + ';max-recv-level=' + match[1] + level
  })
}

async function authenticate(s, username, password) {
  // Only retry transport errors, with a fresh challenge. A bad PIN or a
  // rejected ticket must surface immediately, without consuming more attempts.
  for (let attempt = 0; ; attempt++) {
    if (s.cancel.signal.aborted) throw new DOMException('已取消', 'AbortError')
    try {
      return await login(username, password, s.cancel.signal, s.resume)
    } catch (error) {
      if (!(error instanceof TypeError) || attempt >= 1 || s.cancel.signal.aborted) throw error
      status('登录连接中断，正在重新联系主机…')
      await new Promise(resolve => setTimeout(resolve, 1500))
    }
  }
}

async function connect(s, username, password) {
  const signal = s.cancel.signal
  if (!window.isSecureContext || !window.CompressionStream || !window.DecompressionStream) {
    throw Error('请用新版 Chrome、Edge 或 Safari 在 HTTPS 下打开。')
  }
  const relayOnly = document.documentElement.dataset.signaling === 'public' &&
    (s.retryRelay || new URLSearchParams(location.search).get('relay') === '1')
  const [id, level] = await Promise.all([authenticate(s, username, password), relayOnly ? null : decoderLevel()])
  const { hosted, room, hostKey } = id
  if (signal.aborted) return
  // An authenticated login must leave time for ICE gathering and the answer.
  // The overall recovery limit remains active across reconnect attempts.
  clearTimeout(s.deadline)
  s.deadline = setTimeout(() => reconnect(s, '登录成功，但主机应答超时，请检查网络。'), 30000)
  const viewer = markViewer(s)
  function receive(data) {
    if (signal.aborted) return
    if (data[0] === 'resume') {
      s.resume = { hosted, room, hostKey, ticket: data[1] }
    } else if (data[0] === 'displays') {
      displays(s, data[1], data[2])
    } else if (data[0] === 'beat') {
      heartbeat(s)
    } else {
      receiveHeartbeat(s, data)
    }
  }

  let secret, pc, failure = 'WebRTC 连接失败。'
  function fallback() {
    if (signal.aborted || s.relay) return
    if (s.opened) return reconnect(s, 'WebRTC 已中断，请重新连接。')
    if (!secret) return reconnect(s, failure)
    s.relay = true
    clearTimeout(s.deadline)
    if (pc) {
      pc.ontrack = pc.onconnectionstatechange = null
      if (s.channel) s.channel.onclose = s.channel.onopen = s.channel.onmessage = null
      if (s.motion) s.motion.onmessage = null
      pc.close()
      s.pc = null
      video.srcObject = null
    }
    s.motion = { readyState: 'closed' }
    status('正在切换到加密中继 ppng.io，延迟可能较高…')
    s.deadline = setTimeout(() => reconnect(s, '中继超时，请检查两端到 ppng.io 的连接。'), 25000)
    runRelay(s, secret, receive).catch(error => {
      if (active === s && !signal.aborted) reconnect(s, connectionError(error, '中继连接'))
    })
  }

  const servers = [{ urls: 'stun:stun.cloudflare.com:3478' }, ...id.ice]
  async function makeOffer() {
    pc = s.pc = new RTCPeerConnection({ iceServers: servers, bundlePolicy: 'max-bundle' })
    const tr = pc.addTransceiver('video', { direction: 'recvonly' })
    const codecs = window.RTCRtpReceiver?.getCapabilities?.('video')?.codecs
    if (codecs && tr.setCodecPreferences) {
      const h264 = codecs.filter(c => c.mimeType.toLowerCase() === 'video/h264' && /packetization-mode=1/.test(c.sdpFmtpLine))
      if (!h264.length) throw Error('当前浏览器未启用 H.264 视频。')
      tr.setCodecPreferences([...h264, ...codecs.filter(c => c.mimeType.toLowerCase() === 'video/rtx')])
    }
    pc.ontrack = event => {
      if (signal.aborted || s.relay) return
      for (const property of ['jitterBufferTarget', 'playoutDelayHint']) {
        if (property in event.receiver) {
          try { event.receiver[property] = 0 } catch {}
        }
      }
      video.srcObject = new MediaStream([event.track])
      video.play().catch(() => { if (!signal.aborted && !s.relay) note('点按画面播放') })
    }
    const channel = s.channel = pc.createDataChannel('controls')
    s.motion = pc.createDataChannel('motion', { ordered: false, maxRetransmits: 0 })
    channel.onopen = () => { if (!s.relay) opened(s) }
    channel.onmessage = s.motion.onmessage = event => {
      if (!s.relay) receive(JSON.parse(event.data))
    }
    status(servers.length > 1 ? '正在探测直连和 TURN 线路…' : '正在探测直连线路…')
    await pc.setLocalDescription(await pc.createOffer())
    await gather(pc, signal, servers.length > 1 ? 5500 : 3500)
    if (signal.aborted) return
    const sdp = pc.localDescription.sdp
    if (!sdp.includes('a=candidate:')) throw Error('未找到 WebRTC 网络地址。')
    return offerWithLevel(sdp.trimEnd(), level) + '\r\n' + viewer + (hosted ? '' : 'a=x-fd-https:1\r\n')
  }
  let offer = { transport: 'https-v1', viewer }
  if (!relayOnly) {
    try {
      offer = await makeOffer()
    } catch (error) {
      if (hosted) throw error
      // Public hosts can relay even when no usable WebRTC offer is available.
    }
  }
  if (signal.aborted) return
  status('正在等待 Linux 响应…')
  const result = await exchange(id, signal, offer)
  if (signal.aborted) return
  if (result?.error === 'direct-only') throw Error('Linux 已限制为仅直连，当前浏览器无法建立 WebRTC。')
  if (!hosted && result?.relay) secret = binary(result.relay)
  const answer = typeof result === 'string' ? result : result.sdp
  if (!answer) return fallback()
  const relay = / typ relay /.test(offer + answer)
  failure = relay ? 'WebRTC 连接失败，请检查 TURN 端口和网络。' :
    hosted ? '直连失败，专用站点未返回可用的 TURN 地址。' :
    '直连失败，请更新 Linux 快连到 0.2.1 并确认未使用 --direct。'
  status(relay ? '正在选择 WebRTC 线路…' : '正在建立 WebRTC 直连…')
  clearTimeout(s.deadline)
  s.deadline = setTimeout(fallback, secret ? 6500 : 16000)
  pc.onconnectionstatechange = () => {
    if (signal.aborted || s.relay) return
    if (pc.connectionState === 'failed') fallback()
    if (s.opened && pc.connectionState === 'disconnected') holdInput(s)
    if (s.opened && pc.connectionState === 'connected') heartbeat(s)
  }
  s.channel.onclose = () => s.opened ? reconnect(s, '对端已断开。') : fallback()
  try { await pc.setRemoteDescription({ type: 'answer', sdp: answer }) }
  catch (error) {
    if (!secret) throw error
    fallback()
  }
}
