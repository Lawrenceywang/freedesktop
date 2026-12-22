// A per-connection window marker, unrelated to the user's ID or credentials.
// Only Linux viewers can be running on the captured Xorg desktop.
function markViewer(s) {
  if (!/Linux|X11/.test(navigator.userAgent) || /Android/.test(navigator.userAgent)) return ''
  const tag = hex(crypto.getRandomValues(new Uint8Array(8)))
  const original = document.title
  document.title = 'freedesktop [FD-' + tag + '] · 远程桌面'
  s.cancel.signal.addEventListener('abort', () => {
    document.title = original
    $('mirrorHint').hidden = true
  }, { once: true })
  return 'a=x-fd-viewer:' + tag + '\r\n'
}

function updateMirror(s, monitors, current) {
  const local = monitors.filter(m => m.local).map(m => m.id)
  const moved = local.includes(current) && !s.localDisplays?.includes(current)
  s.localDisplays = local
  const other = monitors.find(m => !m.local)
  // Move away when the browser moves onto the captured screen. A deliberate
  // selection of that screen is respected: the host masks just our window.
  if (moved && other && s.pendingDisplay == null) {
    switchDisplay(s, other.id)
    note('已避开控制窗口，切到屏幕 ' + other.id)
  }
  const hint = $('mirrorHint')
  hint.hidden = !(local.length && (current === 0 || local.includes(current)))
  if (!hint.hidden) hint.textContent = '已遮住本机控制窗口，移开窗口即可查看下方内容'
}
