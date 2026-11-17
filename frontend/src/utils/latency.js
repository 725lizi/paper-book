// 官方口径埋点：话音结束 → TTS 首音。
//
// 一次语音问答 = 一个 run，里面放若干 span：
//   speech_end  ：用户点“停止并识别”的那一刻（锚点，dur_ms=0，attrs.marker=true）
//   answer_ready：后端把答案返回的时刻
//   playback    ：TTS 首音时刻，attrs.first_audio_at_ms
//
// e2e_voice_ms = first_audio_at_ms - speech_end.start_ms，
// 只在 backend=real 且未标 warmup/demo/failed 的 run 上计入达标率。
import { API_BASE_URL } from '../api/client.js'

export const TARGET_MS = 2000

export function nowMs() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') {
    return performance.now()
  }
  return Date.now()
}

function makeRunId() {
  const random = Math.random().toString(36).slice(2, 8)
  return `run_${Date.now().toString(36)}_${random}`
}

export function createRun({ backend = 'real', warmup = false, demo = false, failed = false, attrs = {} } = {}) {
  const run = {
    runId: makeRunId(),
    backend,
    warmup,
    demo,
    failed,
    attrs: { ...attrs },
    spans: [],
  }

  run.span = (name, startMs, durMs = 0, extra = {}) => {
    run.spans.push({
      name,
      start_ms: Math.round(Number(startMs) || 0),
      dur_ms: Math.round(Number(durMs) || 0),
      attrs: extra,
    })
    return run
  }

  run.markFailed = (reason) => {
    run.failed = true
    if (reason) run.attrs.error = String(reason).slice(0, 200)
    return run
  }

  run.toPayload = () => ({
    run_id: run.runId,
    backend: run.backend,
    warmup: Boolean(run.warmup),
    demo: Boolean(run.demo),
    failed: Boolean(run.failed),
    attrs: run.attrs,
    spans: run.spans,
  })

  run.flush = async () => {
    if (!run.spans.length) return null
    try {
      return await postRuns([run.toPayload()])
    } catch {
      // 埋点失败不能影响现场问答，静默丢弃
      return null
    }
  }

  return run
}

export async function postRuns(runs) {
  const response = await fetch(`${API_BASE_URL}/api/latency/spans`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ runs }),
    keepalive: true,
  })
  if (!response.ok) throw new Error(`埋点上报失败（HTTP ${response.status}）`)
  return response.json()
}

export async function getLatencySummary({ days = 0 } = {}) {
  const response = await fetch(`${API_BASE_URL}/api/latency/summary?days=${days}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    cache: 'no-store',
  })
  if (!response.ok) throw new Error(`延迟统计读取失败（HTTP ${response.status}）`)
  return response.json()
}
