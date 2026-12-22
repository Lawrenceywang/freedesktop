// One verified login per controller location. Query parameters (including
// the release number and relay preference) must not split a saved login.
function rememberLogin() {
  const scope = document.documentElement.dataset.signaling + ':' + location.pathname.replace(/\/index\.html$/, '/')
  const account = $('username'), pin = $('password'), toggle = $('remember')
  const forget = $('forget'), hint = $('saveHint')
  const defaultPlaceholder = pin.placeholder
  let saved = '', touched = false, busy = false, locked = false, unavailable = false
  let unreadable = false

  function record(mode, operation) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open('freedesktop-logins', 1)
      let expired = false
      const timer = setTimeout(() => { expired = true; reject() }, 2000)
      open.onupgradeneeded = () => open.result.createObjectStore('logins')
      open.onerror = () => { clearTimeout(timer); reject() }
      open.onsuccess = () => {
        clearTimeout(timer)
        const db = open.result
        try {
          if (expired) return
          const tx = db.transaction('logins', mode)
          const request = operation(tx.objectStore('logins'))
          tx.oncomplete = () => resolve(request.result)
          tx.onabort = () => reject()
        } catch (error) {
          reject(error)
        } finally {
          db.close()
        }
      }
    })
  }

  async function read() {
    const item = await record('readonly', store => store.get(scope))
    if (!item) return null
    try {
      const plain = await crypto.subtle.decrypt(
        { name: 'AES-GCM', iv: item.iv, additionalData: utf8.encode(scope) }, item.key, item.data)
      const result = JSON.parse(text.decode(plain))
      if (typeof result.username !== 'string' || !result.username || result.username.length > 32 ||
          typeof result.password !== 'string' || !/^\d{6}$/.test(result.password)) throw Error('无效的登录记录')
      return result
    } catch (error) {
      unreadable = true
      throw error
    }
  }

  function matching() {
    return saved && saved.toLowerCase() === account.value.trim().toLowerCase()
  }

  function refresh() {
    const reuse = matching() && toggle.checked
    pin.required = !reuse
    pin.placeholder = reuse ? '已记住密码，可直接连接' : defaultPlaceholder
    toggle.disabled = locked || unavailable || busy
    forget.hidden = !saved && !unreadable
    forget.disabled = locked || busy
  }

  async function clear(clearFields) {
    if (locked || busy) return
    touched = busy = true
    toggle.checked = false
    refresh()
    try {
      await record('readwrite', store => store.delete(scope))
      if (clearFields) account.value = pin.value = ''
      unreadable = unavailable = false
      saved = ''
      hint.textContent = '已清除本浏览器保存的登录。'
    } catch {
      hint.textContent = '清除失败，请在浏览器设置中清除此网站的数据。'
    } finally {
      busy = false
      refresh()
    }
  }

  async function save(username, password) {
    if (!toggle.checked || unavailable || busy) return
    busy = true
    refresh()
    try {
      const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
      const iv = crypto.getRandomValues(new Uint8Array(12))
      const data = await crypto.subtle.encrypt(
        { name: 'AES-GCM', iv, additionalData: utf8.encode(scope) }, key,
        utf8.encode(JSON.stringify({ username, password })))
      await record('readwrite', store => store.put({ key, iv, data }, scope))
      saved = username
      hint.textContent = ''
    } catch {
      toggle.checked = false
      hint.textContent = '此浏览器未能保存登录，下次请重新输入。'
    } finally {
      busy = false
    }
    refresh()
  }

  async function passwordFor(username) {
    // Re-read on explicit submission so deletion in another tab takes effect.
    if (matching() && toggle.checked && !busy) {
      const login = await read().catch(() => null)
      if (login && login.username.toLowerCase() === username.toLowerCase()) return login.password
    }
    toggle.checked = false
    refresh()
    throw Error('保存的登录不可用，请重新输入密码。')
  }

  account.addEventListener('input', () => {
    touched = true
    if (saved && !matching()) toggle.checked = false
    refresh()
  })
  pin.addEventListener('input', () => { touched = true })
  toggle.onchange = () => {
    touched = true
    if (!toggle.checked && saved && matching()) return clear(false)
    hint.textContent = toggle.checked ? '使用此浏览器的人都能连接，请仅在个人设备上勾选。' : ''
    refresh()
  }
  forget.onclick = () => clear(true)
  // Never overwrite a password-manager fill or a user typing during startup.
  read().then(login => {
    if (!login || locked) return
    saved = login.username
    if (!touched && !pin.value && (!account.value || matching())) {
      account.value = login.username
      toggle.checked = true
    }
    refresh()
  }).catch(() => {
    unavailable = true
    toggle.checked = false
    hint.textContent = '此浏览器无法读取登录记录，仍可手动连接。'
    refresh()
  })
  return {
    save, passwordFor,
    lock(value) { locked = value; touched = true; refresh() }
  }
}
