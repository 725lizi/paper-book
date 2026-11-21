import { useCallback, useEffect, useRef, useState } from 'react'
import {
  getAppVersion,
  getM4Demo,
  getM4History,
  postAsrChunk,
  postAsrRedecode,
  postM4Ask,
  postM4Audio,
  resetAsrSession,
} from '../api/client.js'
import { pcmToBase64, startWavRecording } from '../utils/audio.js'
import { createRun, getLatencySummary, nowMs, TARGET_MS } from '../utils/latency.js'
import { getM4SessionId } from '../utils/session.js'

// 编译期注入的构建号；和服务端 /api/version 不一致就说明这个标签页是旧页面
const APP_VERSION = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'dev'


function pickChineseVoice(synth) {
  const voices = synth.getVoices()
  return voices.find((voice) => voice.lang?.toLowerCase().startsWith('zh'))
}

function speak(text) {
  if (!window.speechSynthesis) return
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = 'zh-CN'
  utterance.rate = 0.92
  const chinese = pickChineseVoice(window.speechSynthesis)
  if (chinese) utterance.voice = chinese
  window.speechSynthesis.speak(utterance)
}

// 第一次 speak 往往要给浏览器加载语音包，慢 200~500ms；先无声“预热”一句。
function primeSpeech() {
  const synth = window.speechSynthesis
  if (!synth) return
  synth.getVoices()
  try {
    const utterance = new SpeechSynthesisUtterance(' ')
    utterance.volume = 0
    utterance.lang = 'zh-CN'
    synth.speak(utterance)
  } catch {
    // 预热失败不影响正式播报
  }
}

// 播报并在“首音真的响了”时返回 performance.now()，用于官方口径首音计时。
// 起播失败（浏览器策略/没有声音）返回 null，调用方把这次 run 标成 failed。
function speakAndWaitFirstAudio(text) {
  return new Promise((resolve) => {
    if (!window.speechSynthesis || !text) {
      resolve(null)
      return
    }
    const synth = window.speechSynthesis
    synth.cancel()
    const utterance = new SpeechSynthesisUtterance(text)
    utterance.lang = 'zh-CN'
    utterance.rate = 0.92
    const chinese = pickChineseVoice(synth)
    if (chinese) utterance.voice = chinese

    let settled = false
    const timer = setTimeout(() => finish(null), 10000)
    function finish(value) {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve(value)
    }
    utterance.onstart = () => finish(nowMs())
    utterance.onerror = () => finish(null)
    synth.speak(utterance)
  })
}

function formatMs(value) {
  if (value === null || value === undefined) return '—'
  return `${Math.round(value)}ms`
}

function formatRate(summary) {
  if (!summary || summary.pass_rate === null || summary.pass_rate === undefined) return '—'
  return `${(summary.pass_rate * 100).toFixed(1)}%`
}

function makeRunId() {
  const random = Math.random().toString(36).slice(2, 8)
  return `asr_${Date.now().toString(36)}_${random}`
}

// 收尾时补一小段静音，让 Vosk 把最后一个词吐完（16kHz/16bit，约 0.2 秒）
function tailSilence(ms = 200) {
  return new Int16Array(Math.round((16000 * ms) / 1000))
}

// 允许在途的分片数上限：超过就认定流式跟不上，收尾改走整段兜底
const MAX_PENDING_CHUNKS = 4
// 收尾时愿意等分片排空的时间；超过才放弃流式。服务端已改成“入队即返回”，
// 正常情况几乎不用等；给到 1.5 秒是为了兜住机器很慢时的解码积压，避免误判失败。
const MAX_QUEUE_WAIT_MS = 1500

export default function Chat() {
  const [sessionId] = useState(() => getM4SessionId())
  const [demo, setDemo] = useState(null)
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [recording, setRecording] = useState(false)
  const [error, setError] = useState('')
  const [autoSpeak, setAutoSpeak] = useState(true)
  const [streaming, setStreaming] = useState(true)
  const [warmupMode, setWarmupMode] = useState(false)
  const [noCountMode, setNoCountMode] = useState(false)
  const [lastRun, setLastRun] = useState(null)
  const [summary, setSummary] = useState(null)
  const [liveText, setLiveText] = useState('')
  const [asrConfidence, setAsrConfidence] = useState(null)
  const [serverVersion, setServerVersion] = useState('')
  const [fallbackNotice, setFallbackNotice] = useState('')
  const recorderRef = useRef(null)
  const runIdRef = useRef('')
  const chainRef = useRef(Promise.resolve())
  // 还有多少片在路上；积压太多说明网络/识别跟不上，这时宁可放弃流式走整段兜底，
  // 也不能让“收尾”排在长队后面等，否则 2 秒门槛直接被自己的队列拖爆。
  const pendingChunksRef = useRef(0)
  const streamBrokenRef = useRef(false)
  // 分片上传失败的原因：不记下来，现场只会看到“退回整段上传”，永远查不到根因
  const chunkErrorRef = useRef('')

  async function refreshHistory() {
    const data = await getM4History(sessionId)
    setHistory(data.turns || [])
  }

  const refreshSummary = useCallback(async () => {
    try {
      setSummary(await getLatencySummary())
    } catch {
      setSummary(null)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      getM4Demo({ signal: controller.signal }),
      getM4History(sessionId, { signal: controller.signal }),
    ])
      .then(([demoData, historyData]) => {
        setDemo(demoData)
        setHistory(historyData.turns || [])
      })
      .catch((reason) => {
        if (reason?.name !== 'AbortError') setError(reason?.message || 'M4服务加载失败')
      })
    getAppVersion({ signal: controller.signal })
      .then((data) => setServerVersion(String(data?.version || '')))
      .catch(() => setServerVersion(''))
    refreshSummary()
    return () => controller.abort()
  }, [sessionId, refreshSummary])

  // 提前把系统语音包读出来：第一次 speak 前就绪，能少 100~400ms 的起播等待
  useEffect(() => {
    const synth = window.speechSynthesis
    if (!synth) return undefined
    const warm = () => synth.getVoices()
    warm()
    synth.addEventListener?.('voiceschanged', warm)
    return () => synth.removeEventListener?.('voiceschanged', warm)
  }, [])

  // 单个分片上传：失败先重试一次。绝大多数“流式莫名其妙退回整段”都是
// 一次瞬时失败（连接复用/后端正好在解码）被当成致命错误，重试就能救回来。
  async function uploadChunk(payload) {
    try {
      return await postAsrChunk(runIdRef.current, payload, { final: false })
    } catch (first) {
      chunkErrorRef.current = `retry:${first?.message || first}`
      return await postAsrChunk(runIdRef.current, payload, { final: false })
    }
  }

  async function sendQuestion(question) {
    const text = String(question || '').trim()
    if (!text || busy) return
    setBusy(true)
    setError('')
    try {
      primeSpeech()
      const data = await postM4Ask(text, sessionId)
      setInput('')
      await refreshHistory()
      if (autoSpeak && data?.answer) speak(data.answer)
    } catch (reason) {
      setError(reason?.message || '书内问答失败')
    } finally {
      setBusy(false)
    }
  }

  async function toggleRecording() {
    if (busy) return
    setError('')

    if (!recording) {
      primeSpeech()
      runIdRef.current = makeRunId()
      chainRef.current = Promise.resolve()
      pendingChunksRef.current = 0
      streamBrokenRef.current = false
      chunkErrorRef.current = ''
      setLiveText('')
      setAsrConfidence(null)
      try {
        recorderRef.current = await startWavRecording({
          onChunk: streaming
            ? (int16) => {
                if (streamBrokenRef.current) return
                // 顺序上传，避免分片乱序导致识别错字
                const payload = pcmToBase64(int16)
                pendingChunksRef.current += 1
                if (pendingChunksRef.current > MAX_PENDING_CHUNKS) {
                  // 已经排不上队了，后面不再入队，收尾时直接走整段兜底
                  streamBrokenRef.current = true
                }
                chainRef.current = chainRef.current
                  .then(() => uploadChunk(payload))
                  .then((result) => {
                    if (result?.partial) setLiveText(result.partial)
                  })
                  .catch((error) => {
                    streamBrokenRef.current = true
                    chunkErrorRef.current = String(error?.message || error || 'unknown')
                  })
                  .finally(() => {
                    pendingChunksRef.current = Math.max(0, pendingChunksRef.current - 1)
                  })
              }
            : undefined,
        })
        setRecording(true)
      } catch (reason) {
        setError(reason?.message || '无法启动录音')
      }
      return
    }

    // 官方口径起点：用户点“停止并识别”的这一刻 = 话音结束
    const speechEndMs = nowMs()
    setRecording(false)
    setBusy(true)

    const run = createRun({
      backend: 'real',
      warmup: warmupMode,
      demo: noCountMode,
      attrs: {
        page: 'chat',
        mode: streaming ? 'voice-stream' : 'voice-whole',
        session_id: sessionId,
        page_version: APP_VERSION,
      },
    })
    run.span('speech_end', speechEndMs, 0, { marker: true })
    setFallbackNotice('')

    let stopped = null
    let remainder = null
    try {
      stopped = await recorderRef.current.stop()
      recorderRef.current = null
      remainder = stopped.remainder
    } catch (reason) {
      run.markFailed(reason?.message || 'record_stop_failed')
      setError(reason?.message || '录音失败')
      await run.flush()
      setBusy(false)
      return
    }
    if (stopped?.durationMs) run.attrs.audio_ms = stopped.durationMs

    try {
      let question = ''
      const backlog = pendingChunksRef.current
      // 收尾策略：先给在途分片一点点时间排空（最多 250ms），排空了照常走流式。
      // 只有确实排不空才放弃——因为兜底要 3 秒以上，为了省 250ms 而多花 3 秒不划算。
      if (streaming && !streamBrokenRef.current) {
        await Promise.race([
          chainRef.current,
          new Promise((resolve) => setTimeout(resolve, MAX_QUEUE_WAIT_MS)),
        ])
      }
      const remaining = pendingChunksRef.current
      const canStream = streaming && !streamBrokenRef.current && remaining === 0
      if (!canStream && streaming) {
        // 分片积压或中途失败：最后一小段排在长队后面等，比整段重识别还慢，
        // 所以释放会话、改走整段上传（慢但确定能出结果）。
        run.span('stream_abandoned', nowMs(), 0, {
          pending: backlog,
          remaining,
          broken: streamBrokenRef.current,
          error: chunkErrorRef.current || null,
        })
        try {
          await resetAsrSession(runIdRef.current)
        } catch {
          // 释放失败不影响兜底路径
        }
      }
      if (canStream) {
        try {
          // 前面的分片已按序到达，再发最后一片
          const tail = remainder && remainder.length ? pcmToBase64(remainder) : ''
          const last = await postAsrChunk(runIdRef.current, tail || pcmToBase64(tailSilence()), {
            final: true,
          })
          run.span('asr_final', nowMs(), 0, {
            chunks: last?.chunks ?? null,
            audio_ms: last?.audio_ms ?? null,
            elapsed_ms: last?.elapsed_ms ?? null,
            confidence: last?.confidence ?? null,
            // 把识别结果原文记进日志：现场“听错了”时有据可查，不用靠回忆
            text: String(last?.text || '').slice(0, 80),
          })
          const confidence = typeof last?.confidence === 'number' ? last.confidence : null
          setAsrConfidence(confidence)
          question = String(last?.text || '').trim()
          setLiveText(question)

          // 没识别出字，或逐词置信度偏低（多半丢词/断句）→ 让服务端拿留存的音频
          // 再做一次整段识别。比让用户重说或退回慢速上传更稳，代价是这次会慢约 2 秒。
          if (!question || (confidence !== null && confidence < 0.5)) {
            try {
              const redo = await postAsrRedecode(runIdRef.current)
              const retryText = String(redo?.text || '').trim()
              run.span('asr_redecode', nowMs(), 0, {
                reason: question ? 'low_confidence' : 'empty',
                before: question.slice(0, 40),
                confidence,
                elapsed_ms: redo?.elapsed_ms ?? null,
              })
              if (retryText) {
                question = retryText
                setLiveText(retryText)
                setAsrConfidence(null)
              }
            } catch {
              // 二次识别不可用就走了原来的整段上传兜底
            }
          }
        } catch {
          question = ''
        }
      }

      let data
      if (question) {
        // 流式识别成功：只剩文字问答，检索本身是毫秒级
        data = await postM4Ask(question, sessionId)
        data = { ...data, original_question: question, input_modality: 'voice' }
        run.span('answer_ready', nowMs(), 0, { route: 'stream' })
      } else {
        // 兜底：走整段上传路径（慢，但保证能用）
        const reason = !streaming
          ? 'streaming-off'
          : streamBrokenRef.current
            ? 'stream-broken'
            : backlog > MAX_PENDING_CHUNKS
              ? 'backlog'
              : 'empty-text'
        run.backend = 'mixed'
        run.span('asr_fallback', nowMs(), 0, { reason, pending: backlog })
        setFallbackNotice(
          `本次没走成流式识别（${reason}），改用整段上传兜底：耗时会明显变长，且不计入达标率。`,
        )
        data = await postM4Audio(stopped.getWav(), sessionId)
        run.span('answer_ready', nowMs(), 0, {
          route: 'whole-upload',
          asr_ms: data?.timing_ms?.asr ?? null,
          speech_total_ms: data?.timing_ms?.speech_total ?? null,
          text: String(data?.original_question || data?.asr_text || '').slice(0, 80),
        })
      }

      const answerReadyMs = nowMs()
      await refreshHistory()
      setLiveText('')

      const answer = data?.answer || ''
      if (autoSpeak && answer) {
        const firstAudioMs = await speakAndWaitFirstAudio(answer)
        if (firstAudioMs === null) {
          run.markFailed('tts_first_audio_missing')
        } else {
          const e2e = firstAudioMs - speechEndMs
          run.span('playback', firstAudioMs, 0, {
            first_audio_at_ms: firstAudioMs,
            tts_start_ms: Math.round(firstAudioMs - answerReadyMs),
          })
          setLastRun({
            e2e,
            ok: e2e <= TARGET_MS,
            backend: run.backend,
            counted: !warmupMode && !noCountMode && run.backend === 'real',
            question: data?.original_question || '',
            ttsStartMs: firstAudioMs - answerReadyMs,
            asrMs: run.spans?.length
              ? Math.round(
                  (run.spans.find((span) => span.name === 'answer_ready')?.start_ms || 0) - speechEndMs,
                )
              : null,
          })
        }
      } else {
        run.markFailed('auto_speak_off')
      }
    } catch (reason) {
      run.markFailed(reason?.message || 'voice_qa_failed')
      setError(reason?.message || '语音问答失败')
    } finally {
      await run.flush()
      refreshSummary()
      setBusy(false)
    }
  }

  return (
    <section className='page-stack'>
      <header className='card hero'>
        <p className='eyebrow'>Chat · 书内问答</p>
        <h2>问故事情节，答案带出处</h2>
        <p className='lead'>
          支持文字和麦克风提问。语音提问边说边识别，说完只补最后一小段，回答会自动播报
          并记录“话音结束 → TTS 首音”的延迟。
        </p>
        <div className='hero-actions'>
          <span className='stream-badge'>会话 {sessionId}</span>
          <span className='stream-badge' title='前端构建号；与服务端不一致说明这个标签页是旧页面'>
            页面版本 {APP_VERSION}
            {serverVersion && serverVersion !== APP_VERSION ? ` / 服务端 ${serverVersion}` : ''}
          </span>
          {demo?.book && <span className='placeholder-chip'>{demo.book.title}</span>}
        </div>
      </header>

      {serverVersion && serverVersion !== APP_VERSION && (
        <div className='backend-banner'>
          当前标签页是旧版本（页面 {APP_VERSION} / 服务端 {serverVersion}），
          <strong>按 Ctrl+F5 强制刷新</strong>后再测，否则跑的可能是改之前的代码。
        </div>
      )}
      {fallbackNotice && <div className='backend-banner'>{fallbackNotice}</div>}
      {!streaming && (
        <div className='backend-banner'>
          “边说边识别”已关闭：本次会走整段上传，实测约 3.2 秒，<strong>必然不达标</strong>，
          且不计入达标率。正式测试请把它勾上。
        </div>
      )}

      {error && <div className='backend-banner'>{error}</div>}

      <div className='chat-layout'>
        <article className='card chat-card'>
          <div className='section-head'>
            <div>
              <p className='eyebrow'>M4对话</p>
              <h3>小兔的雨伞 · 样书问答</h3>
            </div>
            <span className='stream-badge'>{streaming ? '流式识别' : '整段识别'}</span>
          </div>
          <div className='quick-prompts'>
            {(demo?.questions || []).map((question) => (
              <button
                className='chip'
                type='button'
                key={question}
                onClick={() => sendQuestion(question)}
                disabled={busy}
              >
                {question}
              </button>
            ))}
          </div>
          <textarea
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                sendQuestion(input)
              }
            }}
            placeholder='例如：小松鼠为什么送松果？'
            rows={4}
            maxLength={1000}
            disabled={busy}
          />
          <div className='chat-actions'>
            <button className='btn btn-primary' type='button' onClick={() => sendQuestion(input)} disabled={busy || !input.trim()}>
              {busy ? '处理中…' : '发送问题'}
            </button>
            <button
              className={`btn ${recording ? 'btn-danger' : 'btn-ghost'}`}
              type='button'
              onClick={toggleRecording}
              disabled={busy || demo?.capabilities?.voice_input === false}
            >
              {recording ? '停止并识别' : '语音提问'}
            </button>
          </div>
          {recording && liveText && <p className='muted'>识别中：{liveText}</p>}
          <div className='chat-actions'>
            <label className='muted'>
              <input type='checkbox' checked={autoSpeak} onChange={(event) => setAutoSpeak(event.target.checked)} /> 回答后自动播报（关闭后不记首音）
            </label>
            <label className='muted'>
              <input type='checkbox' checked={streaming} onChange={(event) => setStreaming(event.target.checked)} /> 边说边识别（关掉退回整段上传）
            </label>
            <label className='muted'>
              <input type='checkbox' checked={warmupMode} onChange={(event) => setWarmupMode(event.target.checked)} /> 预热样本
            </label>
            <label className='muted'>
              <input type='checkbox' checked={noCountMode} onChange={(event) => setNoCountMode(event.target.checked)} /> 演示/失败（不计入）
            </label>
          </div>
          {demo?.capabilities?.voice_input === false && (
            <p className='muted'>Vosk模型未安装，语音输入暂不可用；文字问答仍可演示。</p>
          )}
        </article>

        <article className='card answer-card'>
          <div className='section-head'>
            <div>
              <p className='eyebrow'>延迟达标（话音结束 → TTS 首音）</p>
              <h3>本次 {formatMs(lastRun?.e2e)}</h3>
            </div>
            <span className='stream-badge'>
              {lastRun ? (lastRun.ok ? '达标' : '未达标') : `目标 ≤ ${TARGET_MS}ms`}
            </span>
          </div>
          <p className='muted'>
            今日有效 {summary?.valid ?? 0} 次，达标 {summary?.pass ?? 0} 次，达标比例 {formatRate(summary)}；
            p95 {formatMs(summary?.p95_ms)}（仅参考）。
            {lastRun && !lastRun.counted && ' 本次为预热/演示/降级样本，不计入达标率。'}
          </p>
          {lastRun?.question && (
            <p className='muted'>
              识别为：{lastRun.question}
              {typeof asrConfidence === 'number' && `（置信度 ${(asrConfidence * 100).toFixed(0)}%）`}
              {typeof asrConfidence === 'number' && asrConfidence < 0.6 && ' —— 偏低，可能听错了，可重说一遍'}
            </p>
          )}
          {lastRun && (
            <p className='muted'>
              拆解：话音结束 → 有答案 {formatMs(lastRun.asrMs)}，TTS 起播 {formatMs(lastRun.ttsStartMs)}；
              本次走 {lastRun.backend === 'real' ? '流式识别' : '整段兜底（不计入）'}。
            </p>
          )}
          <div className='chat-actions'>
            <button className='btn btn-small btn-ghost' type='button' onClick={refreshSummary}>
              刷新统计
            </button>
          </div>
          <div className='history-list'>
            {history.length === 0 && <p className='empty-state'>先问一个绘本问题。</p>}
            {history.map((turn) => (
              <div className='history-turn' key={turn.turn_id}>
                <span className='history-modality'>{turn.modality}</span>
                <p className='answer-question'>问：{turn.user?.question || turn.user?.asr_text || '点击了画面'}</p>
                <p className='answer-text'>{turn.assistant?.answer || '已记录触控位置'}</p>
                {turn.assistant?.evidence_pages?.length > 0 && (
                  <span className='muted'>证据页：{turn.assistant.evidence_pages.join('、')}</span>
                )}
                {turn.assistant?.video_clips?.map((clip) => (
                  <span className='video-chip' key={`${turn.turn_id}-${clip.shot_id}`}>
                    {clip.page_no}页 · {clip.start}s–{clip.end}s
                  </span>
                ))}
                {turn.assistant?.answer && (
                  <button className='btn btn-small btn-ghost' type='button' onClick={() => speak(turn.assistant.answer)}>
                    朗读回答
                  </button>
                )}
              </div>
            ))}
          </div>
        </article>
      </div>
    </section>
  )
}