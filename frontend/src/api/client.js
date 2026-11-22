// 后端 API 客户端：封装健康检查、一次性聊天与 SSE 流式解析。
const RAW_BASE_URL = import.meta.env.VITE_API_BASE_URL || ''

export const API_BASE_URL = RAW_BASE_URL.trim().replace(/\/+$/, '')

const HEALTH_TIMEOUT_MS = 6000
const CHAT_TIMEOUT_MS = 60000

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'API_ERROR', cause } = {}) {
    super(message, cause ? { cause } : undefined)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export function isAbortError(error) {
  return error?.name === 'AbortError'
}

function buildUrl(path) {
  return `${API_BASE_URL}${path}`
}

function formatValidationDetail(detail) {
  if (!Array.isArray(detail)) return ''
  return detail
    .map((item) => {
      const field = Array.isArray(item?.loc)
        ? item.loc.filter((part) => part !== 'body').join('.')
        : ''
      const message = item?.msg || '参数不合法'
      return field ? `${field}：${message}` : message
    })
    .join('；')
}

async function readErrorDetail(response) {
  const contentType = response.headers.get('content-type') || ''
  try {
    if (contentType.includes('application/json')) {
      const data = await response.json()
      if (typeof data?.detail === 'string') return data.detail
      const validation = formatValidationDetail(data?.detail)
      if (validation) return validation
      if (typeof data?.message === 'string') return data.message
      return ''
    }

    const text = (await response.text()).trim()
    return text ? text.slice(0, 300) : ''
  } catch {
    return ''
  }
}

function friendlyHttpMessage(status) {
  if (status === 422) return '输入内容不合法，请检查后重试。'
  if (status === 429) return '请求太频繁了，请稍后再试。'
  if (status === 503) return '模型服务未就绪，请检查后端 .env 中的 API Key。'
  if (status === 502) return '模型服务暂时不可用，请稍后重试。'
  if (status === 504) return '模型响应超时，请稍后重试。'
  if (status >= 500) return '后端服务异常，请稍后重试。'
  return `请求失败（HTTP ${status}）。`
}

async function assertOk(response) {
  if (response.ok) return
  const detail = await readErrorDetail(response)
  throw new ApiError(detail || friendlyHttpMessage(response.status), {
    status: response.status,
    code: 'HTTP_ERROR',
  })
}

async function fetchWithTimeout(url, options = {}, timeoutMs = CHAT_TIMEOUT_MS) {
  const externalSignal = options.signal
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)

  const forwardAbort = () => controller.abort()
  if (externalSignal) {
    if (externalSignal.aborted) controller.abort()
    else externalSignal.addEventListener('abort', forwardAbort, { once: true })
  }

  try {
    return await fetch(url, { ...options, signal: controller.signal })
  } catch (error) {
    if (externalSignal?.aborted) throw error
    if (controller.signal.aborted) {
      throw new ApiError('请求超时，请确认后端服务已经启动。', {
        code: 'TIMEOUT',
        cause: error,
      })
    }
    throw new ApiError('无法连接后端服务，请确认地址正确且服务已启动。', {
      code: 'NETWORK_ERROR',
      cause: error,
    })
  } finally {
    clearTimeout(timer)
    externalSignal?.removeEventListener('abort', forwardAbort)
  }
}

async function readJson(response, fallbackMessage) {
  try {
    return await response.json()
  } catch {
    throw new ApiError(fallbackMessage, {
      status: response.status,
      code: 'BAD_RESPONSE',
    })
  }
}

export async function getHealth({ signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/health'),
    {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal,
    },
    HEALTH_TIMEOUT_MS,
  )

  await assertOk(response)
  const data = await readJson(response, '健康检查返回了无法解析的数据。')

  if (data?.status !== 'ok') {
    throw new ApiError('健康检查返回异常状态，后端可能尚未就绪。', {
      status: response.status,
      code: 'BAD_HEALTH',
    })
  }

  return data
}

export async function postChat(messages, { signal } = {}) {
  if (!Array.isArray(messages) || messages.length === 0) {
    throw new ApiError('消息不能为空。', { code: 'INVALID_INPUT' })
  }

  const response = await fetchWithTimeout(
    buildUrl('/api/chat'),
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify({ messages }),
      signal,
    },
    CHAT_TIMEOUT_MS,
  )

  await assertOk(response)
  const data = await readJson(response, '后端返回了无法解析的聊天结果。')

  if (typeof data?.content !== 'string') {
    throw new ApiError('后端返回格式不正确：缺少 content 字段。', {
      status: response.status,
      code: 'BAD_RESPONSE',
    })
  }

  return data.content
}

function parseSseBlock(block) {
  let eventName = 'message'
  const dataLines = []

  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue

    const colonIndex = line.indexOf(':')
    const field = colonIndex === -1 ? line : line.slice(0, colonIndex)
    let value = colonIndex === -1 ? '' : line.slice(colonIndex + 1)
    if (value.startsWith(' ')) value = value.slice(1)

    if (field === 'event') eventName = value
    else if (field === 'data') dataLines.push(value)
  }

  if (dataLines.length === 0) return { done: false, content: '' }

  const data = dataLines.join('\n')
  if (data.trim() === '[DONE]') return { done: true, content: '' }

  let payload
  try {
    payload = JSON.parse(data)
  } catch {
    return { done: false, content: '' }
  }

  if (eventName === 'error' || payload?.detail) {
    const detail =
      typeof payload?.detail === 'string'
        ? payload.detail
        : '流式生成失败，请重试。'
    throw new ApiError(detail, {
      status: Number(payload?.code) || 502,
      code: 'STREAM_ERROR',
    })
  }

  return {
    done: false,
    content: typeof payload?.content === 'string' ? payload.content : '',
  }
}

export async function streamChat(message, onChunk, { signal } = {}) {
  if (typeof message !== 'string' || message.trim() === '') {
    throw new ApiError('消息不能为空。', { code: 'INVALID_INPUT' })
  }

  const url = `${buildUrl('/api/chat/stream')}?message=${encodeURIComponent(message)}`
  let response

  try {
    response = await fetch(url, {
      method: 'GET',
      headers: { Accept: 'text/event-stream' },
      cache: 'no-store',
      signal,
    })
  } catch (error) {
    if (isAbortError(error) || signal?.aborted) throw error
    throw new ApiError('无法连接流式接口，请确认后端服务已经启动。', {
      code: 'NETWORK_ERROR',
      cause: error,
    })
  }

  await assertOk(response)

  if (!response.body) {
    throw new ApiError('当前浏览器不支持流式读取，请更换现代浏览器。', {
      code: 'NO_STREAM',
    })
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let fullText = ''
  let finished = false

  const handleBlock = (block) => {
    if (!block.trim()) return
    const result = parseSseBlock(block)
    if (result.done) {
      finished = true
      return
    }
    if (result.content) {
      fullText += result.content
      onChunk?.(result.content)
    }
  }

  try {
    while (!finished) {
      const { value, done } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true })
      buffer = buffer.replace(/\r\n/g, '\n')

      let boundary = buffer.indexOf('\n\n')
      while (boundary !== -1 && !finished) {
        const block = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        handleBlock(block)
        boundary = buffer.indexOf('\n\n')
      }
    }

    if (!finished) {
      buffer += decoder.decode()
      if (buffer.trim()) handleBlock(buffer)
    }
  } catch (error) {
    if (isAbortError(error) || signal?.aborted) throw error
    if (error instanceof ApiError) throw error
    throw new ApiError('流式连接中断，请重试。', {
      code: 'STREAM_ERROR',
      cause: error,
    })
  } finally {
    try {
      await reader.cancel()
    } catch {
      // 连接已关闭时 cancel 可能抛错，忽略即可。
    }
    try {
      reader.releaseLock()
    } catch {
      // 释放失败不影响已经收到的内容。
    }
  }

  return fullText
}

// ===== 生成流水线（pipeline）：上传绘本、查任务、问答、触控 =====

export async function uploadPdf(file, { signal } = {}) {
  const form = new FormData()
  form.append('file', file)
  // FormData 不手动设 Content-Type，让浏览器自动带上 boundary
  const response = await fetchWithTimeout(
    buildUrl('/api/pipeline/run'),
    { method: 'POST', body: form, signal },
    CHAT_TIMEOUT_MS,
  )
  await assertOk(response)
  return readJson(response, '上传绘本返回了无法解析的数据。')
}

export async function getJob(jobId, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl(`/api/pipeline/jobs/${encodeURIComponent(jobId)}`),
    {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal,
    },
    HEALTH_TIMEOUT_MS,
  )
  await assertOk(response)
  return readJson(response, '任务状态返回了无法解析的数据。')
}

export async function askJob(jobId, query, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl(`/api/pipeline/jobs/${encodeURIComponent(jobId)}/ask`),
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify({ query }),
      signal,
    },
    CHAT_TIMEOUT_MS,
  )
  await assertOk(response)
  return readJson(response, '问答返回了无法解析的数据。')
}

export async function tapJob(jobId, target, pageNo = null, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl(`/api/pipeline/jobs/${encodeURIComponent(jobId)}/tap`),
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify({ target, page_no: pageNo ?? null }),
      signal,
    },
    CHAT_TIMEOUT_MS,
  )
  await assertOk(response)
  return readJson(response, '触控返回了无法解析的数据。')
}

// ===== 当前任务 job_id 的本地共享（Read 上传后写入，Touch 直接读取）=====

const CURRENT_JOB_KEY = 'paperbook.currentJobId'

export function saveCurrentJob(jobId) {
  try {
    if (jobId) sessionStorage.setItem(CURRENT_JOB_KEY, jobId)
  } catch {
    // 隐私模式等场景下 sessionStorage 不可用时静默降级，页面仍可手动输入
  }
}

export function getCurrentJob() {
  try {
    return sessionStorage.getItem(CURRENT_JOB_KEY) || ''
  } catch {
    return ''
  }
}

// ===== M1/M2/M4 演示与实时交互（冯硕腾模块）=====

export async function getM1Demo({ signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m1/demo'),
    {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal,
    },
    15000,
  )
  await assertOk(response)
  return readJson(response, 'M1演示数据解析失败。')
}

export async function getM2Demo({ signal } = {}) {
  const response = await fetchWithTimeout(buildUrl('/api/m2/demo'), { signal }, 15000)
  await assertOk(response)
  return readJson(response, 'M2故事分镜解析失败。')
}

export async function getM4Demo({ signal } = {}) {
  const response = await fetchWithTimeout(buildUrl('/api/m4/demo'), { signal }, 15000)
  await assertOk(response)
  return readJson(response, 'M4演示数据解析失败。')
}

export async function postM4Ask(question, sessionId, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/ask'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ question, session_id: sessionId }),
      signal,
    },
    30000,
  )
  await assertOk(response)
  return readJson(response, '书内问答响应解析失败。')
}

export async function postM4Audio(audioBase64, sessionId, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/ask-audio'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ audio_base64: audioBase64, session_id: sessionId }),
      signal,
    },
    60000,
  )
  await assertOk(response)
  return readJson(response, '语音问答响应解析失败。')
}

export async function getM4History(sessionId, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl(`/api/m4/history/${encodeURIComponent(sessionId)}`),
    { signal },
    15000,
  )
  await assertOk(response)
  return readJson(response, '会话历史解析失败。')
}

export async function postM4Touch(payload, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/touch'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
      signal,
    },
    30000,
  )
  await assertOk(response)
  return readJson(response, '触控识别响应解析失败。')
}

// ===== M4 流式识别（说话过程中分片上传，压低“话音结束→首音”的识别耗时）=====

export async function postAsrChunk(runId, pcmBase64, { final = false, sampleRate = 16000 } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/asr-chunk'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ run_id: runId, pcm_base64: pcmBase64, sample_rate: sampleRate, final }),
    },
    final ? 15000 : 8000,
  )
  await assertOk(response)
  return readJson(response, '流式识别响应解析失败。')
}

export async function resetAsrSession(runId) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/asr-reset'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ run_id: runId }),
    },
    8000,
  )
  await assertOk(response)
  return readJson(response, '流式识别会话释放失败。')
}

// 流式结果为空/置信度低时，让服务端用留存的音频再做一次整段识别（更准，约 2 秒）
export async function postAsrRedecode(runId) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/asr-redecode'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ run_id: runId }),
    },
    20000,
  )
  await assertOk(response)
  return readJson(response, '二次识别响应解析失败。')
}

// 视频暂停帧上的点击：浏览器传当前帧截图 + 点击坐标
export async function postM4TouchFrame(payload, { signal } = {}) {
  const response = await fetchWithTimeout(
    buildUrl('/api/m4/touch-frame'),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
      signal,
    },
    30000,
  )
  await assertOk(response)
  return readJson(response, '帧识别响应解析失败。')
}

// 服务端当前托管的前端构建版本；用来判断当前标签页是不是旧页面
export async function getAppVersion({ signal } = {}) {
  const response = await fetchWithTimeout(buildUrl('/api/version'), { signal }, 8000)
  if (!response.ok) throw new Error(`版本读取失败（HTTP ${response.status}）`)
  return response.json()
}
