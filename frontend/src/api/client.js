const BASE = '/api'

export function getToken() {
  return (window.agentRuntime && window.agentRuntime.token) || ''
}

async function request(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) }
  const token = getToken()
  if (token) headers['X-Local-Token'] = token
  const res = await fetch(BASE + path, { ...options, headers })
  if (res.status === 204) return null
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`
    try {
      const data = await res.json()
      if (data && data.detail) detail = data.detail
    } catch (e) {
      /* ignore */
    }
    throw new Error(detail)
  }
  return res.json()
}

export const api = {
  get: (p) => request(p),
  post: (p, body) => request(p, { method: 'POST', body: JSON.stringify(body ?? {}) }),
  put: (p, body) => request(p, { method: 'PUT', body: JSON.stringify(body ?? {}) }),
  patch: (p, body) => request(p, { method: 'PATCH', body: JSON.stringify(body ?? {}) }),
  del: (p) => request(p, { method: 'DELETE' })
}

export async function streamChat(sessionId, content, handlers = {}, opts = {}) {
  // 兼容旧调用方式：第 4 个参数直接传 AbortSignal
  const options = opts && typeof opts.aborted === 'boolean' ? { signal: opts } : opts || {}
  const headers = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers['X-Local-Token'] = token

  const res = await fetch(`${BASE}/sessions/${sessionId}/chat`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      content,
      attachments: options.attachments || [],
      force_budget: !!options.forceBudget,
      skills: options.skills || [],
      tools: options.tools || [],
      quick: options.quick || []
    }),
    signal: options.signal
  })
  if (!res.ok || !res.body) {
    let msg = `请求失败（${res.status}）`
    try {
      const data = await res.json()
      if (data && data.detail) msg = data.detail
    } catch (e) {
      /* ignore */
    }
    throw new Error(msg)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const raw = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)

      let event = 'message'
      let data = ''
      for (const line of raw.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data += line.slice(5).trim()
      }
      if (!data) continue

      let payload = {}
      try {
        payload = JSON.parse(data)
      } catch (e) {
        continue
      }

      if (handlers.onEvent) handlers.onEvent(event, payload)
      if (event === 'token') {
        if (handlers.onToken) handlers.onToken(payload.text || '')
      } else if (event === 'error') {
        if (handlers.onError) handlers.onError(payload.message || '未知错误')
      } else if (event === 'done') {
        if (handlers.onDone) handlers.onDone(payload)
      }
    }
  }
}

// 通用 SSE：POST 一个 JSON 请求体，把事件逐个回调给 onEvent(event, payload)
export async function streamPost(path, body, handlers = {}, opts = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers['X-Local-Token'] = token
  const res = await fetch(BASE + path, {
    method: 'POST',
    headers,
    body: JSON.stringify(body ?? {}),
    signal: opts.signal
  })
  if (!res.ok || !res.body) {
    let msg = `请求失败（${res.status}）`
    try {
      const data = await res.json()
      if (data && data.detail) msg = data.detail
    } catch (e) {
      /* ignore */
    }
    throw new Error(msg)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const raw = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      let event = 'message'
      let data = ''
      for (const line of raw.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data += line.slice(5).trim()
      }
      if (!data) continue
      let payload = {}
      try {
        payload = JSON.parse(data)
      } catch (e) {
        continue
      }
      if (handlers.onEvent) handlers.onEvent(event, payload)
    }
  }
}

export async function fetchBlob(path) {
  const headers = {}
  const token = getToken()
  if (token) headers['X-Local-Token'] = token
  const res = await fetch(BASE + path, { headers })
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`
    try {
      const data = await res.json()
      if (data && data.detail) detail = data.detail
    } catch (e) {
      /* ignore */
    }
    throw new Error(detail)
  }
  return res.blob()
}

export async function uploadFile(path, file, fields = {}) {
  const headers = {}
  const token = getToken()
  if (token) headers['X-Local-Token'] = token
  const fd = new FormData()
  for (const [k, v] of Object.entries(fields)) fd.append(k, v == null ? '' : String(v))
  fd.append('file', file, file.name || 'upload.bin')
  const res = await fetch(BASE + path, { method: 'POST', headers, body: fd })
  let data = null
  try {
    data = await res.json()
  } catch (e) {
    data = null
  }
  if (!res.ok) {
    throw new Error((data && data.detail) || `上传失败（${res.status}）`)
  }
  return data
}
