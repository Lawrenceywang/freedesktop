// A ping on the reliable control stream and a tiny unordered pulse take
// independent paths through SCTP. A pulse confirms the last ping the host saw.
function heartbeat(s) {
  if (active !== s || s.closing || !s.opened) return
  const stamp = Math.round(performance.now())
  if (s.channel.bufferedAmount < 4096) send(s, ['ping', stamp])
  if (s.motion.readyState === 'open') send(s, ['pulse', stamp], true)
}

function holdInput(s) {
  if (s.holding || s.closing) return
  s.holding = true
  s.syncControl()
  $('toggle').disabled = true
  $('toggle').textContent = '恢复中…'
  // Changing relay resolution here would queue another full frame.
  if (!s.relay && $('mode').value === 'auto' && s.target === 2) selectMode(s, 1)
  note('网络波动，已暂停输入，正在恢复…')
}

function receiveHeartbeat(s, [kind, stamp, a, b, mode, sync]) {
  if (!s.opened || (kind !== 'pulse' && kind !== 'pong')) return
  const now = performance.now()
  const age = now - stamp
  if (!Number.isFinite(stamp) || age < -1) return
  // Late authenticated replies mean the path is alive, but must not
  // authorize queued input or release a hold until a fresh reply arrives.
  if (s.relay && kind === 'pong' && age < 18000 && stamp > (s.relayStamp ?? -1)) {
    s.relayStamp = stamp
    s.relayReplyAt = now
  }
  if (age > (s.relay ? 4000 : 3000)) return
  if (kind === 'pong') {
    s.rtt = Math.max(0, Math.round(age))
    s.cost = b
    s.encoder = a
    s.mode = mode
  } else {
    // The pulse alone proves that only the motion stream is working.
    if (!Number.isFinite(a) || now - a > 3000) return
    stamp = a
    sync = b
  }
  if (stamp <= s.confirmed) return
  s.confirmed = stamp
  if (s.holding || sync) {
    s.holding = false
    $('toggle').disabled = false
    s.syncControl()
    if (!document.hidden) note(s.wantsControl ? '连接已恢复' : '已恢复画面 · 控制已暂停')
  }
}

function visibility(s) {
  // The relay handshake already delivered a full image. Don't queue
  // another full desktop ahead of the first pong.
  const initialRelay = s.relay && !s.wasHidden && !document.hidden
  if (!initialRelay) send(s, ['visible', !document.hidden])
  s.wasHidden = document.hidden
  if (!document.hidden) {
    s.visibleSince = performance.now()
    s.previous = null
    if (!initialRelay) send(s, ['keyframe'])
    if (!s.relay) video.play().catch(() => {})
  }
  heartbeat(s)
}

function monitor(s) {
  if (active !== s || !s.opened) return
  // Probe first. A backgrounded page may have missed several timer ticks.
  heartbeat(s)
  if (document.hidden || active !== s) return
  const now = performance.now()
  if (now - s.lastTick > 4000) s.visibleSince = now
  s.lastTick = now
  const silence = now - Math.max(s.confirmed, s.visibleSince)
  if (silence > (s.relay ? 4000 : 3000)) holdInput(s)
  if (s.relay) {
    // A complete screen update also flushes small control replies from
    // buffering mobile networks, including when running with an older host.
    if (now - (s.lastRelayBytes ?? s.lastRelayFrame ?? s.opened) > 4000 && now - (s.recoveryFrame ?? 0) > 4000) {
      s.recoveryFrame = now
      send(s, ['keyframe'])
    }
    if (now - Math.max(s.relayReplyAt || 0, s.visibleSince) > 18000) {
      reconnect(s, '中继控制回执超时，请检查手机网络后重新连接。')
    }
  } else if (silence > 12000) reconnect(s, '控制通道无响应。')
}
