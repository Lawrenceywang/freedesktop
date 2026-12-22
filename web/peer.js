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

function directFailure(offer, answer, iceState) {
  if (iceState === 'connected' || iceState === 'completed') {
    return '两端网络已连通，但 WebRTC 控制通道未能打开。'
  }
  // Report the actual offer and answer. A STUN result is not proof
  // that an address can receive traffic from the other device.
  const missing = []
  if (!/ typ srflx\b/.test(offer)) missing.push('浏览器')
  if (!/ typ srflx\b/.test(answer)) missing.push('Linux')
  return missing.length
    ? '直连未建立。' + missing.join('、') + '未提供 STUN 映射地址。'
    : '两端都获得了 STUN 映射地址，但直连检查未通过。'
}

async function authenticate(s, username, password) {
  // Only retry transport errors, with a fresh challenge. A bad PIN or a
  // rejected ticket must surface immediately, without consuming more attempts.
  for (let attempt = 0; ; attempt++) {
    if (s.cancel.signal.aborted) throw new DOMException('已取消', 'AbortError')
    try {
      return await login(username, password, s.cancel.signal, s.resume, s.expectedHost)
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
  // Authentication can succeed even when the subsequent ICE checks fail.
  if (s.remember) {
    await remembered.save(username, password)
    if (signal.aborted) return
  }
  s.expectedHost = hostKey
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
  if (relayOnly && !s.relayReason) {
    s.relayReason = s.retryRelay ? '正在恢复上次的中继连接。' : '本次选择了仅中继，已跳过直连。'
  }
  function fallback() {
    if (signal.aborted || s.relay) return
    if (s.opened) return reconnect(s, 'WebRTC 已中断，请重新连接。')
    if (!hosted && result?.retry === true && s.retryLogin && !s.directRetry) {
      return s.retryLogin(true)
    }
    if (!hosted && pc && answer && !s.relayReason) {
      s.relayReason = directFailure(offer, answer, pc.iceConnectionState)
    }
    if (!hosted && !secret) {
      return reconnect(s, '主机处于仅直连模式。' + (s.relayReason || failure) + (s.iceSummary || ''))
    }
    if (!secret) return reconnect(s, failure)
    s.relay = true
    s.relayReason ||= '未能建立 WebRTC 直连。'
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
    s.deadline = setTimeout(() => reconnect(s, s.lastRelayFrame ?
      '收到了画面，但操作通道未确认。' : '未收到中继画面，请检查两端网络。'), 40000)
    runRelay(s, secret, receive).catch(error => {
      if (active !== s || signal.aborted) return
      if (s.retryLogin && (error instanceof TypeError || error instanceof RelayClosed)) return s.retryLogin()
      reconnect(s, connectionError(error, '中继连接'))
    })
  }

  const stun = ['stun:stun.cloudflare.com:3478']
  if (!hosted) stun.push('stun:stun.l.google.com:19302')
  if (s.directRetry) stun.reverse()
  const servers = [{ urls: stun }, ...id.ice]
  let localProfile
  async function makeOffer() {
    pc = s.pc = new RTCPeerConnection({ iceServers: servers, bundlePolicy: 'max-bundle' })
    const candidates = []
    pc.onicecandidate = event => {
      if (event.candidate?.type === 'srflx') candidates.push(event.candidate)
    }
    const tr = pc.addTransceiver('video', { direction: 'recvonly' })
    const codecs = window.RTCRtpReceiver?.getCapabilities?.('video')?.codecs
    if (codecs && tr.setCodecPreferences) {
      const h264 = codecs.filter(c => c.mimeType.toLowerCase() === 'video/h264' && /packetization-mode=1/.test(c.sdpFmtpLine))
      if (!h264.length) {
        s.relayReason = '当前浏览器未启用 H.264 视频。'
        throw Error(s.relayReason)
      }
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
    status(id.ice.length ? '正在探测直连和 TURN 线路…' :
      s.directRetry ? '第二次直连，正在重新获取网络地址…' : '正在探测直连线路…')
    await pc.setLocalDescription(await pc.createOffer())
    await gather(pc, signal, id.ice.length || s.directRetry ? 5500 : 3500)
    if (signal.aborted) return
    // This protocol sends one offer. A STUN response that arrives after
    // exchange() would never reach the host.
    if (!hosted && pc.iceGatheringState !== 'complete' && !/ typ srflx\b/.test(pc.localDescription.sdp)) {
      status('正在等待浏览器获取网络映射地址…')
      await gather(pc, signal, 3000)
      if (signal.aborted) return
    }
    const sdp = pc.localDescription.sdp
    pc.onicecandidate = null
    localProfile = iceProfile(sdp, candidates)
    if (localProfile.mapped && localProfile.mapping === 'unknown' && pc.getStats) {
      // Run alongside signaling without making a working connection wait.
      pc.getStats().then(report => {
        if (!signal.aborted) localProfile.mapping = statsProfile(report).mapping
      }).catch(() => {})
    }
    if (!sdp.includes('a=candidate:')) {
      s.relayReason = '浏览器未找到 WebRTC 网络地址。'
      throw Error(s.relayReason)
    }
    let extensions = viewer
    if (!hosted) {
      extensions += 'a=x-fd-https:1\r\n'
      if (s.directRetry) extensions += 'a=x-fd-retry:2\r\n'
      else if (s.retryLogin) extensions += 'a=x-fd-retry:1\r\n'
    }
    return offerWithLevel(sdp.trimEnd(), level) + '\r\n' + extensions
  }
  let offer = { transport: 'https-v1', viewer }
  if (!relayOnly) {
    try {
      offer = await makeOffer()
    } catch (error) {
      if (hosted) throw error
      s.relayReason ||= '浏览器无法启动 WebRTC 直连。'
    }
  }
  if (signal.aborted) return
  status('正在等待 Linux 响应…')
  let result
  try {
    result = await exchange(id, signal, offer)
  } catch (error) {
    if (!signal.aborted && s.retryLogin && error instanceof TypeError) return s.retryLogin()
    throw error
  }
  if (signal.aborted) return
  if (result?.error === 'direct-only') {
    if (relayOnly) throw Error('主机处于仅直连模式。请点下方的“改为优先直连”再登录。')
    throw Error('主机处于仅直连模式。' + s.relayReason)
  }
  if (result?.error === 'negotiation') throw Error('Linux 未能完成 WebRTC 协商，请检查网络或更换浏览器。')
  if (!hosted && result?.relay) secret = binary(result.relay)
  const answer = typeof result === 'string' ? result : result.sdp
  if (!answer) {
    if (!relayOnly && typeof offer === 'string') s.relayReason = 'Linux 未能完成 WebRTC 协商。'
    return fallback()
  }
  s.iceSummary = iceSummary(localProfile, iceProfile(answer))
  const relay = / typ relay /.test(offer + answer)
  if (hosted) failure = relay ? 'WebRTC 连接失败，请检查 TURN 端口和网络。' :
    '直连失败，专用站点未返回可用的 TURN 地址。'
  status(relay ? '正在选择 WebRTC 线路…' : s.directRetry ? '正在第二次尝试直连…' : '正在建立 WebRTC 直连…')
  clearTimeout(s.deadline)
  const wait = result?.retry ? 7000 : !secret ? 16000 : s.directRetry ? 11000 : 6500
  s.deadline = setTimeout(fallback, wait)
  pc.onconnectionstatechange = () => {
    if (signal.aborted || s.relay) return
    if (pc.connectionState === 'failed') fallback()
    if (s.opened && pc.connectionState === 'disconnected') holdInput(s)
    if (s.opened && pc.connectionState === 'connected') heartbeat(s)
  }
  s.channel.onclose = () => s.opened ? reconnect(s, '对端已断开。') : fallback()
  try { await pc.setRemoteDescription({ type: 'answer', sdp: answer }) }
  catch (error) {
    if (hosted) throw error
    s.relayReason = '浏览器未能应用 Linux 的 WebRTC 应答。'
    fallback()
  }
}
