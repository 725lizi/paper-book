import { useEffect, useRef, useState } from 'react'
import { getM4Demo, getM4History, postM4Ask, postM4Audio, postM4VoiceFull } from '../api/client.js'
import { startWavRecording } from '../utils/audio.js'
import { getM4SessionId } from '../utils/session.js'


function playServerAudio(base64, mimeType = 'audio/mpeg') {
  if (!base64) return
  const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0))
  const url = URL.createObjectURL(new Blob([bytes], { type: mimeType }))
  const audio = new Audio(url)
  audio.onended = () => URL.revokeObjectURL(url)
  audio.onerror = () => URL.revokeObjectURL(url)
  audio.play().catch(() => URL.revokeObjectURL(url))
}


function speak(text, language = 'zh') {
  if (!window.speechSynthesis) return
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = language === 'en' ? 'en-US' : 'zh-CN'
  utterance.rate = 0.92
  const voices = window.speechSynthesis.getVoices()
  const voice = voices.find((item) => item.lang?.toLowerCase().startsWith(language === 'en' ? 'en' : 'zh'))
  if (voice) utterance.voice = voice
  window.speechSynthesis.speak(utterance)
}

export default function Chat() {
  const [sessionId] = useState(() => getM4SessionId())
  const [bookId, setBookId] = useState('official_zh')
  const [demo, setDemo] = useState(null)
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [recording, setRecording] = useState(false)
  const [error, setError] = useState('')
  const recorderRef = useRef(null)

  async function refreshHistory() {
    const data = await getM4History(sessionId)
    setHistory(data.turns || [])
  }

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
    return () => controller.abort()
  }, [sessionId])

  async function sendQuestion(question) {
    const text = String(question || '').trim()
    if (!text || busy) return
    setBusy(true)
    setError('')
    try {
      await postM4Ask(text, sessionId, bookId)
      setInput('')
      await refreshHistory()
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
    setRecording(false)
    setBusy(true)
    try {
      const audioBase64 = await recorderRef.current.stop()
      recorderRef.current = null
      let result
      try {
        result = await postM4VoiceFull(audioBase64, sessionId, bookId)
      } catch (reason) {
        if (reason?.status === 404 || reason?.status === 503) {
          result = await postM4Audio(audioBase64, sessionId, bookId)
        } else {
          throw reason
        }
      }
      if (result?.answer_audio_base64) {
        playServerAudio(result.answer_audio_base64, result.answer_audio_format === 'mp3' ? 'audio/mpeg' : undefined)
      }
      await refreshHistory()
    } catch (reason) {
      setError(reason?.message || '语音问答失败')
    } finally {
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
          多模态对话历史。
        </p>
        <div className='hero-actions'>
          <span className='stream-badge'>会话 {sessionId}</span>
          {demo?.books?.[bookId] && <span className='placeholder-chip'>{demo.books[bookId].title}</span>}
          {demo?.books && (
            <div className='book-switch'>
              {Object.entries(demo.books).map(([key, book]) => (
                <button
                  className={`chip${bookId === key ? ' is-active' : ''}`}
                  type='button'
                  key={key}
                  onClick={() => setBookId(key)}
                >
                  {book.language === 'en' ? 'English' : '中文'} · {book.title}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>

      {error && <div className='backend-banner'>{error}</div>}

      <div className='chat-layout'>
        <article className='card chat-card'>
          <div className='section-head'>
            <div>
              <p className='eyebrow'>M4对话</p>
              <h3>{demo?.books?.[bookId]?.title || '书中问答'}</h3>
            </div>
            <span className='stream-badge'>本地证据检索</span>
          </div>
          <div className='quick-prompts'>
            {(demo?.books?.[bookId]?.questions || demo?.questions || []).map((question) => (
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
            placeholder={demo?.books?.[bookId]?.language === 'en' ? 'Ask about the story...' : '例如：城堡为什么会倒？'}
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
              disabled={busy || demo?.books?.[bookId]?.voice_input === false}
            >
              {recording ? '停止并识别' : '语音提问'}
            </button>
          </div>
          {demo?.books?.[bookId]?.voice_input === false && (
            <p className='muted'>Vosk模型未安装，语音输入暂不可用；文字问答仍可演示。</p>
          )}
        </article>

        <article className='card answer-card'>
          <div className='section-head'>
            <div>
              <p className='eyebrow'>多模态历史</p>
              <h3>{history.length} 轮对话</h3>
            </div>
            <span className='api-hint'>自动保存于当前会话</span>
          </div>
          <div className='history-list'>
            {history.length === 0 && <p className='empty-state'>先问一个绘本问题。</p>}
            {history.map((turn) => (
              <div className='history-turn' key={turn.turn_id}>
                <span className='history-modality'>{turn.modality}</span>
                {turn.user?.book_id && <span className='history-modality'>{turn.user.book_id}</span>}
                <p className='answer-question'>问：{turn.user?.question || turn.user?.asr_text || '点击了画面'}</p>
                <p className='answer-text'>{turn.assistant?.answer || '已记录触控位置'}</p>
                {turn.assistant?.action && (
                  <span className='muted'>Action: {turn.assistant.action.type}</span>
                )}
                {turn.assistant?.evidence_pages?.length > 0 && (
                  <span className='muted'>证据页：{turn.assistant.evidence_pages.join('、')}</span>
                )}
                {turn.assistant?.video_clips?.map((clip) => (
                  <span className='video-chip' key={`${turn.turn_id}-${clip.shot_id}`}>
                    {clip.page_no}页 · {clip.start}s–{clip.end}s
                  </span>
                ))}
                {turn.assistant?.answer && (
                  <button className='btn btn-small btn-ghost' type='button' onClick={() => speak(turn.assistant.answer, demo?.books?.[turn.user?.book_id]?.language || demo?.books?.[bookId]?.language)}>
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
