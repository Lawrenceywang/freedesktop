const ms = n => Number.isFinite(n) ? Math.round(n) + ' ms' : '—'

function selectMode(s, mode) {
  s.target = mode === 'auto' ? 2 : Number(mode)
  s.good = s.bad = 0
  send(s, ['mode', s.target])
}

function adapt(s, loss, jitter, decode) {
  if ($('mode').value !== 'auto' || !Number.isFinite(loss)) return
  // Keep desktop text readable through transient spikes. Only sustained
  // heavy losses or a deeply buffered stream warrant the lowest resolution.
  const severe = loss > 8 || jitter > 130
  const busy = s.target === 2 ? loss > 3 || jitter > 60 || decode > 22 || s.cost > 32 : severe
  s.bad = busy ? s.bad + 1 : 0
  s.good = !busy && loss < 1 && !(jitter > 35 || decode > 15 || s.cost > 24) ? s.good + 1 : 0
  if (s.bad >= 3 && s.target === 2) selectMode(s, 1)
  else if (s.bad >= 6 && s.target === 1) selectMode(s, 0)
  else if (s.good >= 10 && s.target < 2) selectMode(s, s.target + 1)
}

function describeRoute(stats) {
  for (const stat of stats.values()) {
    if (stat.type !== 'transport' || !stat.selectedCandidatePairId) continue
    const pair = stats.get(stat.selectedCandidatePairId)
    if (!pair) continue
    const local = stats.get(pair.localCandidateId)
    const remote = stats.get(pair.remoteCandidateId)
    if (!local || !remote) continue
    const relay = [local, remote].find(x => x.candidateType === 'relay')
    const addresses = [local, remote].map(c => iceLiteral(c.address) || iceLiteral(c.ip)).filter(Boolean)
    const families = new Set(addresses.map(ip => ip.includes(':') ? 'IPv6' : 'IPv4'))
    const direct = families.size === 1 ? '直连 · ' + [...families][0] : '直连'
    $('route').textContent = relay ? 'TURN ' + (relay.relayProtocol || '中继').toUpperCase() : direct
    $('path').textContent = $('route').textContent
    $('network').textContent = ms(pair.currentRoundTripTime * 1000)
  }
}

async function measure(s) {
  const now = performance.now()
  if (document.hidden) return
  if (s.relay) {
    const elapsed = now - (s.sampleTime ?? s.opened)
    const fps = Math.round(1000 * (s.relayFrames - (s.sampleFrames || 0)) / Math.max(1, elapsed))
    if (elapsed > 500) {
      s.sampleTime = now
      s.sampleFrames = s.relayFrames
      $('summary').textContent = '往返 ' + ms(s.rtt) + ' · ' + (fps ? fps + ' fps' : '静态画面')
      $('loss').textContent = fps + ' fps / —'
    }
    $('rtt').textContent = ms(s.rtt)
    $('encode').textContent = (s.encoder || '') + ' ' + ms(s.cost)
    $('pixels').textContent = $('relayScreen').width + ' × ' + $('relayScreen').height
    return
  }
  if (video.readyState < 2 && now - s.visibleSince > 12000) return reconnect(s, '未收到视频，请检查 Xorg 和编码器。')
  if (s.measuring) return
  s.measuring = true
  let stats
  try { stats = await s.pc.getStats() } catch { return } finally { s.measuring = false }
  if (s !== active) return
  describeRoute(stats)
  $('rtt').textContent = ms(s.rtt)
  $('encode').textContent = (s.encoder || '') + ' ' + ms(s.cost)
  for (const st of stats.values()) {
    if (st.type !== 'inbound-rtp' || (st.kind || st.mediaType) !== 'video') continue
    const prev = s.previous
    s.previous = st
    if (!prev || st.id !== prev.id) continue
    const delta = key => st[key] - prev[key]
    const perFrame = (time, count) => delta(count) > 0 ? 1000 * delta(time) / delta(count) : NaN
    const jitter = perFrame('jitterBufferDelay', 'jitterBufferEmittedCount')
    const decode = perFrame('totalDecodeTime', 'framesDecoded')
    const lost = Math.max(0, delta('packetsLost'))
    const loss = 100 * lost / (delta('packetsReceived') + lost)
    const fps = st.framesPerSecond ?? Math.round(delta('framesDecoded') * 1000 / delta('timestamp'))
    const rate = Number.isFinite(fps) ? Math.round(fps) + ' fps' : '—'
    $('summary').textContent = '往返 ' + ms(s.rtt) + ' · ' + rate
    $('pixels').textContent = video.videoWidth + ' × ' + video.videoHeight
    $('decode').textContent = ms(jitter) + ' / ' + ms(decode)
    $('loss').textContent = rate + ' / ' + (Number.isFinite(loss) ? loss.toFixed(1) + '%' : '—')
    if (delta('framesDecoded') > 0) s.lastFrame = now
    if (delta('framesDecoded') === 0 && now - s.visibleSince > 1500) {
      send(s, ['keyframe'])
      if (now - Math.max(s.lastFrame || 0, s.visibleSince) > 12000) {
        return reconnect(s, '视频中断，正在重新连接。')
      }
    }
    adapt(s, loss, jitter, decode)
  }
}

// Poll only during a user-requested sample. Match alternating black/white
// blocks in a decoded frame, so neither a pong nor an older frame can count.
function probe(s) {
  if (!video.requestVideoFrameCallback || video.readyState < 2) {
    $('result').textContent = '请在支持视频帧回调的浏览器收到画面后再测。'
    return
  }
  const canvas = document.createElement('canvas')
  canvas.width = 48
  canvas.height = 16
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  const samples = []
  let bit = 0, start, callback, deadline, next
  $('probe').disabled = true
  $('result').classList.remove('over')
  $('result').textContent = '正在等待第一个视频标记…'

  function stop(message) {
    video.cancelVideoFrameCallback(callback)
    clearTimeout(deadline)
    clearTimeout(next)
    send(s, ['probe', null])
    s.stopProbe = null
    $('probe').disabled = false
    $('result').textContent = message
  }
  function frame(now, meta) {
    ctx.drawImage(video, 0, 0, 48, 16, 0, 0, 48, 16)
    const row = ctx.getImageData(0, 8, 48, 1).data
    const match = [8, 24, 40].every((x, i) => {
      const high = i === 1 ? !bit : bit
      return high ? row[4*x+1] > 180 : row[4*x+1] < 75
    })
    if (!match) {
      callback = video.requestVideoFrameCallback(frame)
      return
    }
    clearTimeout(deadline)
    const display = meta.expectedDisplayTime ?? now
    if (start !== null && display >= start) samples.push(display - start)
    if (samples.length === 20) {
      samples.sort((a,b) => a-b)
      const median = (samples[9] + samples[10]) / 2
      const p95 = samples[18]
      $('result').classList.toggle('over', p95 > 50)
      stop('标记回显中位数 ' + ms(median) + '，P95 ' + ms(p95) +
        (p95 > 50 ? '，超过 50 ms 目标。' : '。') + '不含应用处理时间。')
      return
    }
    $('result').textContent = '回显采样 ' + samples.length + ' / 20'
    bit = 1 - bit
    next = setTimeout(() => sample(false), 50 + Math.random() * 50)
  }
  function sample(warmup) {
    start = warmup ? null : performance.now()
    send(s, ['probe', bit])
    callback = video.requestVideoFrameCallback(frame)
    deadline = setTimeout(() => stop('未检测到视频标记，请稍后重试。'), 2500)
  }
  s.stopProbe = () => stop('已停止测量。')
  sample(true)
}
