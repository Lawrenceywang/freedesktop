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

async function connect(s, username, password) {
  const signal = s.cancel.signal
  let failure = 'WebRTC 连接失败，请重试。'
  if (!window.isSecureContext || !window.RTCPeerConnection || !window.CompressionStream || !window.DecompressionStream) {
    throw Error('请用新版 Chrome、Edge 或 Safari 在 HTTPS 下打开。')
  }
  const [id, level] = await Promise.all([login(username, password, signal, s.resume), decoderLevel()])
  const { hosted, room, hostKey } = id
  const servers = [{ urls: 'stun:stun.cloudflare.com:3478' }, ...id.ice]
  if (signal.aborted) return
  const viewer = markViewer(s)
  const pc = s.pc = new RTCPeerConnection({ iceServers: servers, bundlePolicy: 'max-bundle' })
  const tr = pc.addTransceiver('video', { direction: 'recvonly' })
  const codecs = RTCRtpReceiver.getCapabilities?.('video')?.codecs
  if (codecs && tr.setCodecPreferences) {
    const h264 = codecs.filter(c => c.mimeType.toLowerCase() === 'video/h264' && /packetization-mode=1/.test(c.sdpFmtpLine))
    if (!h264.length) throw Error('当前浏览器未启用 H.264 视频。')
    tr.setCodecPreferences([...h264, ...codecs.filter(c => c.mimeType.toLowerCase() === 'video/rtx')])
  }
  pc.ontrack = event => {
    if (signal.aborted) return
    for (const property of ['jitterBufferTarget', 'playoutDelayHint']) {
      if (property in event.receiver) {
        try { event.receiver[property] = 0 } catch {}
      }
    }
    video.srcObject = new MediaStream([event.track])
    video.play().catch(() => { if (!signal.aborted) note('点按画面播放') })
  }
  pc.onconnectionstatechange = () => {
    if (signal.aborted) return
    if (pc.connectionState === 'failed') reconnect(s, failure)
    if (s.opened && pc.connectionState === 'disconnected') holdInput(s)
    if (s.opened && pc.connectionState === 'connected') heartbeat(s)
  }
  const channel = s.channel = pc.createDataChannel('controls')
  s.motion = pc.createDataChannel('motion', { ordered: false, maxRetransmits: 0 })
  channel.onopen = () => opened(s)
  channel.onclose = () => reconnect(s, '对端已断开。')
  channel.onmessage = s.motion.onmessage = event => {
    if (signal.aborted) return
    const data = JSON.parse(event.data)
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

  status(servers.length > 1 ? '正在探测直连和 TURN 线路…' : '正在探测直连线路…')
  await pc.setLocalDescription(await pc.createOffer())
  await gather(pc, signal, servers.length > 1 ? 5500 : 3000)
  if (signal.aborted) return
  const offer = offerWithLevel(pc.localDescription.sdp, level) + viewer
  if (!offer.includes('a=candidate:')) throw Error('未找到可用网络地址，请检查 WebRTC 设置。')
  status('正在等待 Linux 响应…')
  const answer = await exchange(id, signal, offer)
  if (signal.aborted) return
  const relay = / typ relay /.test(offer + answer)
  failure = relay ? 'WebRTC 连接失败，请检查 TURN 端口和网络。' :
    '直连失败。跨运营商或受限网络请在 Linux 端配置带 TURN 的公网服务。'
  status(relay ? '正在选择 WebRTC 线路…' : '正在建立 WebRTC 直连…')
  clearTimeout(s.deadline)
  s.deadline = setTimeout(() => reconnect(s, failure), 16000)
  await pc.setRemoteDescription({ type: 'answer', sdp: answer })
}
