const $ = id => document.getElementById(id)
const video = $('screen')
let active = null, tipTimer, pageSuspended = false
const remembered = rememberLogin()

function status(message, error = false) {
  if (!$('recovering').hidden) {
    $('recoveryStatus').textContent = '第 ' + active.attempt + ' / ' + backoff.length + ' 次 · ' + message
    return
  }
  $('status').textContent = message
  $('status').classList.toggle('error', error)
}

function recoveryPanel(reason) {
  const show = !!reason
  const entering = show && $('recovering').hidden
  $('room').classList.toggle('recovering', show)
  $('recovering').hidden = !show
  $('recoveryReason').textContent = reason || ''
  $('recoveryStatus').textContent = ''
  if (entering) {
    $('gate').hidden = true
    $('room').hidden = false
    $('stopRecovery').focus({ preventScroll: true })
  } else if (!show) {
    $('stopRecovery').blur()
  }
}

function note(message) {
  clearTimeout(tipTimer)
  $('tip').textContent = message
  $('tip').hidden = false
  tipTimer = setTimeout(() => { $('tip').hidden = true }, 2600)
}

function fit() {
  const surface = active?.relay ? $('relayScreen') : video
  const width = active?.relay ? surface.width : video.videoWidth
  const height = active?.relay ? surface.height : video.videoHeight
  if (!width || !height) return
  const scale = active?.native ? 1 :
    Math.min($('stage').clientWidth / width, $('stage').clientHeight / height)
  surface.style.width = Math.floor(width * scale) + 'px'
  surface.style.height = Math.floor(height * scale) + 'px'
}
new ResizeObserver(fit).observe($('stage'))
video.onresize = fit
video.onloadeddata = fit

function setNative(s, native) {
  s.release?.()
  s.native = native
  setPan(s, false)
  $('viewport').classList.toggle('native', native)
  $('zoom').textContent = native ? '适配' : '1:1'
  $('zoom').title = native ? '适应窗口大小' : '按视频原始像素查看'
  $('zoom').setAttribute('aria-pressed', String(native))
  $('pan').hidden = !native
  $('pan').parentElement.scrollLeft = 0
  fit()
  $('viewport').scrollTo(0, 0)
}

function setPan(s, value) {
  s.panning = value
  $('viewport').classList.toggle('panning', value)
  $('pan').setAttribute('aria-pressed', String(value))
  $('pan').textContent = value ? '结束平移' : '平移'
}

function switchDisplay(s, id) {
  if (s.pendingDisplay != null || id === s.display) return
  s.release?.()
  s.pendingDisplay = id
  $('display').setAttribute('aria-busy', 'true')
  for (const button of $('display').children) {
    button.disabled = true
    if (Number(button.dataset.display) === id) button.setAttribute('aria-busy', 'true')
  }
  send(s, ['display', id])
  // Wait for the host before accepting coordinates for the newly selected screen.
  s.screenTimer = setTimeout(() => {
    if (active === s && s.pendingDisplay != null) reconnect(s, '显示器未响应。')
  }, s.relay ? 15000 : 5000)
}

function displayButton(m, current, side = '') {
  const button = document.createElement('button')
  button.type = 'button'
  button.dataset.display = m.id
  button.setAttribute('aria-pressed', String(current === m.id))
  button.textContent = m.id ? '屏幕 ' + m.id : '全部屏幕'
  const label = [button.textContent]
  if (side) {
    button.dataset.side = side
    label.push(side + '侧')
  }
  if (m.primary) {
    button.classList.add('primary-screen')
    label.push('主屏')
  }
  if (m.local) {
    const tag = document.createElement('span')
    tag.className = 'local-screen'
    tag.textContent = '本机窗口'
    button.append(tag)
    label.push(tag.textContent)
  }
  if (m.width && m.height) label.push(m.width + '×' + m.height)
  button.title = label.join(' · ')
  button.setAttribute('aria-label', button.title)
  return button
}

function displays(s, monitors, current) {
  const picker = $('display')
  const horizontal = monitors.length === 2 && monitors[0].left < monitors[1].left
  const choices = monitors.map((m, i) =>
    displayButton(m, current, horizontal ? (i === 0 ? '左' : '右') : ''))
  if (choices.length > 1) choices.push(displayButton({ id: 0 }, current))
  picker.replaceChildren(...choices)
  picker.hidden = choices.length < 2
  picker.setAttribute('aria-busy', 'false')
  clearTimeout(s.screenTimer)
  s.pendingDisplay = null
  if (s.display !== current) {
    $('viewport').scrollTo(0, 0)
    picker.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }
  s.display = current
  const preferred = s.preferredDisplay
  s.preferredDisplay = null
  if (preferred != null && current !== preferred && monitors.some(m => m.id === preferred && !m.local)) {
    switchDisplay(s, preferred)
  }
  if (typeof updateMirror === 'function') updateMirror(s, monitors, current)
}

function send(s, data, motion = false) {
  if (!s || active !== s || s.leaving) return
  const ch = motion && s.motion?.readyState === 'open' ? s.motion : s.channel
  if (ch?.readyState !== 'open' || (motion && ch.bufferedAmount > 1200)) return
  if (ch.bufferedAmount > 65536) return reconnect(s, '控制通道已阻塞。')
  try { ch.send(JSON.stringify(data)) } catch { reconnect(s, '控制通道已关闭。') }
}

function opened(s) {
  if (active !== s) return
  s.retryLogin = null
  clearTimeout(s.deadline)
  clearTimeout(s.expiry)
  recoveryPanel(null)
  s.opened = s.lastTick = s.visibleSince = s.confirmed = performance.now()
  $('toggle').disabled = false
  $('gate').hidden = true
  $('room').hidden = false
  video.hidden = !!s.relay
  $('relayScreen').hidden = !s.relay
  $('room').classList.toggle('relay', !!s.relay)
  $('route').textContent = s.relay ? '加密中继' : 'WebRTC'
  $('summary').textContent = '连接详情'
  for (const el of document.querySelectorAll('dd')) el.textContent = '—'
  $('path').textContent = s.relay ? 'HTTPS · ppng.io' : 'WebRTC'
  $('iceInfo').textContent = s.iceSummary || ''
  $('probe').hidden = !!s.relay
  $('result').textContent = s.relay ? s.relayReason + '正在使用加密中继，操作延迟可能较高。' :
    '测量控制消息发出到视频标记显示的时间。左上角会短暂闪烁，不含应用处理时间。'
  $('result').classList.remove('over')
  setNative(s, !!s.native)
  bindInput(s)
  selectMode(s, $('mode').value)
  if (s.attempt) note(s.wantsControl ? '已重新连接' : '已重新连接 · 控制已暂停')
  else if (s.relay) note('已切换到加密中继 · 延迟可能较高')
  else note(navigator.maxTouchPoints ? '点按左键 · 长按右键 · 双指滚动' : '已连接 · 可操作')
  visibility(s)
  s.watch = setInterval(() => monitor(s), 1000)
  s.timer = setInterval(() => measure(s), 1000)
  measure(s)
}

function panel(open) {
  $('panel').hidden = !open
  $('metrics').setAttribute('aria-expanded', String(open))
  if (!open) active?.stopProbe?.()
}

function retire(s, logout) {
  s.closing = true
  s.retryLogin = null
  panel(false)
  s.release?.()
  if (logout && s.opened) send(s, ['bye'])
  active = null
  s.resume = null
  clearTimeout(s.deadline)
  clearTimeout(s.expiry)
  clearTimeout(s.retry)
  clearTimeout(s.screenTimer)
  clearInterval(s.watch)
  clearInterval(s.timer)
  s.cancel.abort()
  s.pc?.close()
  video.srcObject = null
  if (s.relay) {
    $('relayScreen').hidden = true
    $('relayScreen').width = 0
    video.hidden = false
    $('room').classList.remove('relay')
  }
  $('display').hidden = true
  $('display').replaceChildren()
  $('display').removeAttribute('aria-busy')
  $('composer').hidden = true
  $('typed').value = ''
}

function finish(s, message, error = true) {
  if (!s || s !== active || s.closing) return
  retire(s, true)
  recoveryPanel(null)
  $('room').hidden = true
  $('gate').hidden = false
  $('cancel').hidden = true
  $('go').hidden = $('username').disabled = $('password').disabled = false
  remembered.lock(false)
  status(message, error)
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
  if (error) $('status').scrollIntoView({ block: 'nearest' })
}

const backoff = [500, 1800, 4000, 8000, 10000]

function reconnect(s, reason) {
  if (active !== s || s.closing) return
  if (s.leaving) return finish(s, '已断开连接。', false)
  if (!s.resume) return finish(s, s.opened ? reason + '未收到恢复凭据，请重新登录。' : reason)
  const stable = s.opened && performance.now() - s.opened >= 30000
  const index = stable ? 0 : s.attempt || 0
  const until = stable || !s.until ? Date.now() + 55000 : s.until
  const failed = reason + ' 自动重连未成功，请检查主机和网络后重新登录。'
  if (index >= backoff.length || Date.now() >= until) return finish(s, failed)
  const next = {
    cancel: new AbortController(), resume: s.resume, attempt: index + 1, until,
    retryRelay: !!s.relay || !!s.retryRelay, relayReason: s.relayReason, iceSummary: s.iceSummary,
    native: s.native, preferredDisplay: s.pendingDisplay ?? s.display ?? s.preferredDisplay,
    wantsControl: !!s.wantsControl && !document.hidden
  }
  retire(s, false)
  active = next
  recoveryPanel(reason)
  next.expiry = setTimeout(() => finish(next, failed), until - Date.now())
  status('操作已暂停，正在恢复连接…')
  const retry = () => {
    if (next !== active) return
    if (Date.now() >= until) return finish(next, failed)
    if (pageSuspended || document.hidden || navigator.onLine === false) {
      next.wantsControl = false
      status('等待网页回到前台或网络恢复…')
      next.retry = setTimeout(retry, 1000)
      return
    }
    status('正在联系 Linux 主机…')
    next.deadline = setTimeout(() => reconnect(next, '重新联系主机超时。'), 35000)
    connect(next).catch(error => {
      if (error instanceof LoginExpired) finish(next, error.message)
      else reconnect(next, connectionError(error, '重新连接'))
    })
  }
  next.retry = setTimeout(retry, backoff[index])
}

function start() {
  if (active) return
  document.activeElement?.blur()
  const username = $('username').value.trim()
  const password = $('password').value
  $('password').value = ''
  $('username').disabled = $('password').disabled = $('go').hidden = true
  remembered.lock(true)
  $('cancel').hidden = false
  status('正在联系 Linux 主机…')
  beginLogin(username, password)
}

function beginLogin(username, password, previous, directRetry = false) {
  const s = active = { cancel: new AbortController() }
  s.remember = !previous && !!password && $('remember').checked
  s.deadline = setTimeout(() => finish(s, '连接超时，请检查用户名、密码和主机状态。'), 38000)
  const attempt = async () => {
    try {
      if (!password) password = await remembered.passwordFor(username)
      if (active === s) await connect(s, username, password)
    } catch (error) {
      if (active === s && !s.cancel.signal.aborted) finish(s, connectionError(error, '连接主机'))
    }
  }
  if (previous) {
    s.expectedHost = previous.expectedHost
    s.retryRelay = previous.relay
    s.directRetry = directRetry || previous.directRetry
    if (s.retryRelay) {
      s.relayReason = previous.relayReason
      s.iceSummary = previous.iceSummary
    }
    status(directRetry ? '首次直连未成功，正在重新探测线路…' : '连接在建立时中断，正在重新联系主机…')
    s.retry = setTimeout(attempt, directRetry ? 1100 : 2200)
    if (!directRetry) return
  }
  // One ICE retry and one transient transport retry before the first ticket.
  // opened() and retire() both discard this callback.
  if (document.documentElement.dataset.signaling === 'public') {
    s.retryLogin = (retryDirect = false) => {
      retire(s, false)
      beginLogin(username, password, s, retryDirect)
    }
  }
  if (!previous) attempt()
}

if (document.documentElement.dataset.signaling === 'public' && new URLSearchParams(location.search).get('relay') === '1') {
  const auto = document.createElement('a')
  auto.href = '?v=0.2.7'
  auto.textContent = '改为优先直连'
  $('relayInfo').replaceChildren('仅用中继，已跳过直连 · ', auto)
}
$('password').oninput = () => {
  if (!active && $('username').value.trim() && /^[0-9]{6}$/.test($('password').value)) $('join').requestSubmit()
}
$('join').onsubmit = event => { event.preventDefault(); start() }
$('cancel').onclick = () => finish(active, '已取消。', false)
$('stopRecovery').onclick = () => {
  if (!$('recovering').hidden) finish(active, '已停止自动重连。', false)
}
$('bye').onclick = async () => {
  const s = active
  if (!s || s.leaving) return
  if (s.relay && s.closeRelay) {
    s.leaving = true
    note('正在断开…')
    await Promise.race([s.closeRelay(), new Promise(resolve => setTimeout(resolve, 2000))])
  }
  finish(s, '已断开连接。', false)
}
$('metrics').onclick = () => panel($('panel').hidden)
$('dismiss').onclick = () => panel(false)
$('probe').onclick = () => probe(active)
$('display').onclick = event => {
  const button = event.target.closest('button[data-display]')
  if (!active?.opened || !button || button.disabled) return
  button.blur()
  switchDisplay(active, Number(button.dataset.display))
}
function toggleZoom() {
  if (!active?.opened) return
  $('zoom').blur()
  setNative(active, !active.native)
  if (active.native) note('已按视频像素显示 · 点「平移」拖动画面')
}
function togglePan() {
  if (!active?.native) return
  $('pan').blur()
  active.release()
  setPan(active, !active.panning)
  note(active.panning ? '拖动画面，点「结束平移」继续操作' : '已退出平移')
}
// A tap just after a scroll can have pointerup but no synthesized click.
// Handle touch on release and leave clicks to the mouse and keyboard.
function viewportButton(id, action) {
  const button = $(id)
  button.onpointerup = event => {
    if (event.pointerType !== 'touch' || !event.isPrimary) return
    const target = document.elementFromPoint(event.clientX, event.clientY)
    if (button.contains(target)) action()
  }
  button.onclick = event => {
    if (event.pointerType !== 'touch' && !event.sourceCapabilities?.firesTouchEvents) action()
  }
}
viewportButton('zoom', toggleZoom)
viewportButton('pan', togglePan)
$('mode').onchange = event => { selectMode(active, event.target.value); event.target.blur() }
$('full').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await $('room').requestFullscreen()
  } catch { note('此浏览器不支持页面全屏，请横屏使用') }
}
// A page kept in the back/forward cache may resume its in-memory session.
// A genuine exit drops the ticket, even when the user chose to remember the PIN.
window.addEventListener('pagehide', event => {
  if (event.persisted && active?.resume && !active.leaving) {
    pageSuspended = true
    active.wantsControl = false
    reconnect(active, '网页已暂停，返回后将尝试恢复连接。')
  } else {
    finish(active, '已断开连接。', false)
  }
})
window.addEventListener('pageshow', () => { pageSuspended = false })
if (document.wasDiscarded) status('系统已回收此页面，请重新登录。', true)
