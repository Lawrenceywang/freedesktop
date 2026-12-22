// Keep motion expendable. Ordered clicks carry absolute positions even if every
// move in a drag is dropped. A sequence number fences off pre-release moves.
function bindInput(s) {
  const signal = s.cancel.signal
  const surface = s.relay ? $('relayScreen') : video
  const on = (element, name, handler) => element.addEventListener(name, handler, { signal })
  const fingers = new Map()
  const modifiers = [...document.querySelectorAll('[data-mod]')]
  const viewport = $('viewport')
  let panStart = null
  let enabled = false, right = false, seq = 0, dragging = false, scrolling = false
  let start = null, lastMove = 0, scroll = 0

  function point(event, action, button = 0, reliable = false) {
    const rect = surface.getBoundingClientRect()
    if (!rect.width || !rect.height) return
    const x = (event.clientX - rect.left) / rect.width
    const y = (event.clientY - rect.top) / rect.height
    const move = action === 'move' && !reliable
    if (move) {
      const now = performance.now()
      if (now - lastMove < 7) return
      lastMove = now
    }
    send(s, ['mouse', x, y, action, button, ++seq], move)
  }

  function setRight(value) {
    right = value
    $('right').setAttribute('aria-pressed', String(value))
  }
  function release() {
    if (enabled) send(s, ['release', ++seq])
    panStart = null
    fingers.clear()
    dragging = scrolling = false
    start = null
    setRight(false)
    for (const key of modifiers) key.setAttribute('aria-pressed', 'false')
  }
  function control(value) {
    s.wantsControl = value
    release()
    enabled = value && !s.holding && !document.hidden
    value = enabled
    send(s, ['enable', value, ++seq])
    $('toggle').setAttribute('aria-pressed', String(value))
    $('toggle').textContent = value ? '暂停控制' : '恢复控制'
    $('stage').classList.toggle('live', value)
    if (!value) $('composer').hidden = true
  }
  function ready() {
    if (s.pendingDisplay != null) return false
    if (s.panning) {
      note('请先结束平移')
      return false
    }
    if (!enabled) note('请先恢复控制')
    else if (!s.relay && video.paused) video.play().catch(() => note('浏览器未允许播放'))
    return enabled && (s.relay || (video.readyState >= 2 && !video.paused))
  }
  function tap(key) {
    send(s, ['key', key, true])
    send(s, ['key', key, false])
  }

  on(surface, 'contextmenu', e => e.preventDefault())
  on(surface, 'pointerdown', e => {
    e.preventDefault()
    if (s.panning) {
      if (!panStart) {
        surface.setPointerCapture(e.pointerId)
        panStart = { id: e.pointerId, x: viewport.scrollLeft + e.clientX, y: viewport.scrollTop + e.clientY }
      }
      return
    }
    if (!ready() || e.button > 2) return
    document.activeElement?.blur()
    surface.setPointerCapture(e.pointerId)
    fingers.set(e.pointerId, e)
    if (fingers.size > 1) {
      if (dragging) send(s, ['release', ++seq])
      dragging = false
      scrolling = true
      scroll = 0
      point(e, 'move', 0, true)
      return
    }
    start = { event: e, button: right ? 2 : e.button, time: performance.now() }
    setRight(false)
    if (e.pointerType !== 'touch') {
      dragging = true
      point(e, 'down', start.button)
    }
  })
  on(surface, 'pointermove', e => {
    if (panStart?.id === e.pointerId) viewport.scrollTo(panStart.x - e.clientX, panStart.y - e.clientY)
    if (s.panning || s.pendingDisplay != null || !enabled || (!s.relay && video.readyState < 2)) return
    const prev = fingers.get(e.pointerId)
    if (!prev) {
      if (e.pointerType === 'mouse' && !fingers.size) point(e, 'move')
      return
    }
    fingers.set(e.pointerId, e)
    if (scrolling) {
      if (fingers.size < 2) return
      scroll += (e.clientY - prev.clientY) / fingers.size
      const steps = Math.trunc(scroll / 16)
      if (steps) {
        send(s, ['scroll', steps])
        scroll -= steps * 16
      }
      return
    }
    if (!dragging) {
      if (Math.hypot(e.clientX - start.event.clientX, e.clientY - start.event.clientY) < 6) return
      dragging = true
      point(start.event, 'down', start.button)
    }
    point(e, 'move')
  })
  on(surface, 'pointerup', e => {
    if (panStart?.id === e.pointerId) panStart = null
    if (!fingers.delete(e.pointerId) || !start) return
    if (!scrolling) {
      const button = !dragging && performance.now() - start.time >= 480 ? 2 : start.button
      if (!dragging) point(e, 'down', button)
      point(e, 'up', button)
    }
    if (!fingers.size) {
      start = null
      dragging = scrolling = false
    }
  })
  for (const event of ['lostpointercapture', 'pointercancel']) {
    on(surface, event, e => {
      if (panStart?.id === e.pointerId) panStart = null
      if (fingers.has(e.pointerId)) release()
    })
  }
  on(surface, 'wheel', e => {
    if (s.panning || !ready()) return
    e.preventDefault()
    point(e, 'move', 0, true)
    send(s, ['scroll', -Math.sign(e.deltaY) * 2])
  })

  function key(e) {
    if (s.panning || s.pendingDisplay != null || !enabled || (!s.relay && video.readyState < 2) || e.isComposing || e.key === 'F11') return
    if (e.target.matches?.('input,select,textarea') ||
        (e.target.matches?.('button') && ['Enter', 'Space'].includes(e.code))) return
    e.preventDefault()
    if (!e.repeat) send(s, ['key', e.code, e.type === 'keydown'])
  }
  on(window, 'keydown', key)
  on(window, 'keyup', key)
  on(window, 'blur', release)
  on(document, 'visibilitychange', () => {
    if (document.hidden) {
      control(false)
      s.stopProbe?.()
    }
    visibility(s)
  })
  on($('toggle'), 'click', () => { control(!enabled); $('toggle').blur() })
  on($('right'), 'click', () => {
    if (ready()) {
      setRight(!right)
      note(right ? '下一次点按使用右键' : '已切回左键')
    }
  })
  for (const button of modifiers) {
    on(button, 'click', () => {
      if (!ready()) return
      const pressed = button.getAttribute('aria-pressed') !== 'true'
      button.setAttribute('aria-pressed', String(pressed))
      send(s, ['key', button.dataset.mod, pressed])
    })
  }
  for (const button of document.querySelectorAll('[data-key]')) {
    on(button, 'click', () => { if (ready()) tap(button.dataset.key) })
  }
  on($('keys'), 'click', () => {
    if (!ready()) return
    $('composer').hidden = false
    $('typed').focus()
  })
  on($('hideKeys'), 'click', () => { $('composer').hidden = true })
  on($('composer'), 'submit', event => {
    event.preventDefault()
    if (!ready()) return
    const chars = [...$('typed').value]
    const shortcut = modifiers.some(button => button.getAttribute('aria-pressed') === 'true')
    if (shortcut && chars.length === 1 && /^[A-Za-z]$/.test(chars[0])) {
      tap('Key' + chars[0].toUpperCase())
      release()
    } else {
      release()
      if (!chars.length) tap('Enter')
      while (chars.length) send(s, ['text', chars.splice(0, 32).join('')])
    }
    $('typed').value = ''
    $('typed').focus()
  })
  s.release = release
  s.syncControl = () => control(s.wantsControl)
  control(s.wantsControl !== false && !document.hidden)
}
