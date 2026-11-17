import { useCallback, useEffect, useRef, useState } from 'react'
import { getM4Demo, getM4History, postM4Ask, postM4Audio } from '../api/client.js'
import { startWavRecording } from '../utils/audio.js'
import { createRun, getLatencySummary, nowMs, TARGET_MS } from '../utils/latency.js'
import { getM4SessionId } from '../utils/session.js'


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

export default function Chat() {
  const [sessionId] = useState(() => getM4SessionId())
  const [demo, setDemo] = useState(null)
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [recording, setRecording] = useState(false)
  const [error, setError] = useState('')
  const [autoSpeak, setAutoSpeak] = useState(true)
  const [warmupMode, setWarmupMode] = useState(false)
  const [noCountMode, setNoCountMode] = useState(false)
  const [lastRun, setLastRun] = useState(null)
  const [summary, setSummary] = useState(null)
  const recorderRef = useRef(null)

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
    refreshSummary()
    return () => controller.abort()
  }, [sessionId, refreshSummary])

  async function sendQuestion(question) {
    const text = String(question || '').trim()
    if (!text || busy) return
    setBusy(true)
    setError('')
    try {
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
      try {
        recorderRef.current = await startWavRecording()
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
      attrs: { page: 'chat', mode: 'voice', session_id: sessionId },
    })
    run.span('speech_end', speechEndMs, 0, { marker: true })

    try {
      const audioBase64 = await recorderRef.current.stop()
      recorderRef.current = null
      const data = await postM4Audio(audioBase64, sessionId)
      run.span('answer_ready', nowMs(), 0, {
        asr_ms: data?.timing_ms?.asr ?? null,
        speech_total_ms: data?.timing_ms?.speech_total ?? null,
      })
      await refreshHistory()

      const answer = data?.answer || ''
      if (autoSpeak && answer) {
        const firstAudioMs = await speakAndWaitFirstAudio(answer)
        if (firstAudioMs === null) {
          run.markFailed('tts_first_audio_missing')
        } else {
          const e2e = firstAudioMs - speechEndMs
          run.span('playback', firstAudioMs, 0, { first_audio_at_ms: firstAudioMs })
          setLastRun({
            e2e,
            ok: e2e <= TARGET_MS,
            backend: 'real',
            counted: !warmupMode && !noCountMode,
          })
        }
      } else {
        // 没自动播报就没有首音时刻，这次 run 不能计入达标率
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
          支持文字和麦克风提问。回答会返回证据页与视频时间段，并保留文字、语音和触控的
          多模态对话历史。语音提问回答后自动播报，并记录“话音结束 → TTS 首音”的延迟。
        </p>
        <div className='hero-actions'>
          <span className='stream-badge'>会话 {sessionId}</span>
          {demo?.book && <span className='placeholder-chip'>{demo.book.title}</span>}
        </div>
      </header>

      {error && <div className='backend-banner'>{error}</div>}

      <div className='chat-layout'>
        <article className='card chat-card'>
          <div className='section-head'>
            <div>
              <p className='eyebrow'>M4对话</p>
              <h3>小兔的雨伞 · 样书问答</h3>
            </div>
            <span className='stream-badge'>本地证据检索</span>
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
          <div className='chat-actions'>
            <label className='muted'>
              <input type='checkbox' checked={autoSpeak} onChange={(event) => setAutoSpeak(event.target.checked)} /> 回答后自动播报（关闭后不记首音）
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
            {lastRun && !lastRun.counted && ' 本次为预热/演示样本，不计入达标率。'}
          </p>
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
