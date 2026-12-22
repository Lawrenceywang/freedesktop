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
  if ($('mode').value === 'auto' && s.target === 2) selectMode(s, 1)
  note('网络波动，已暂停输入，正在恢复…')
}

function receiveHeartbeat(s, [kind, stamp, a, b, mode, sync]) {
  if (!s.opened || (kind !== 'pulse' && kind !== 'pong')) return
  const now = performance.now()
  const age = now - stamp
  if (!Number.isFinite(stamp) || age > 3000 || age < -1) return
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
  send(s, ['visible', !document.hidden])
  if (!document.hidden) {
    s.visibleSince = performance.now()
    s.previous = null
    send(s, ['keyframe'])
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
  if (silence > 3000) holdInput(s)
  if (silence > 12000) reconnect(s, '控制通道无响应。')
}
