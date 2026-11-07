// 对话页：验证一次性问答与 SSE 流式输出，包含加载态、停止按钮与友好错误提示。
import { useEffect, useRef, useState } from 'react'
import { API_BASE_URL, isAbortError, postChat, streamChat } from '../api/client.js'

const QUICK_PROMPTS = [
  '用三句话给 4 岁小朋友讲一个月亮的故事。',
  '绘本里的小熊为什么不想睡觉？',
  '把“快点，别磨蹭了”改得更温柔。',
]

function describeError(error) {
  const message = (error?.message || '请求失败，请稍后重试。').replace(/[。.]$/, '')

  if (error?.code === 'NETWORK_ERROR' || error?.code === 'TIMEOUT') {
    return `${message}。请确认后端已在 8010 端口启动（当前接口：${
      API_BASE_URL || 'Vite 代理'
    }）。`
  }
  if (error?.status === 503) {
    return `${message}。请检查后端 .env 中的模型 Key 是否已配置。`
  }
  if (error?.status === 500 || error?.status === 502) {
    return `${message}。请稍后重试，或查看后端日志。`
  }
  if (error?.code === 'STREAM_ERROR') {
    return `${message}。已保留当前收到的内容，可以重试。`
  }
  return `${message}。`
}

export default function Chat() {
  const [input, setInput] = useState('')
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [error, setError] = useState('')
  const [mode, setMode] = useState(null)
  const controllerRef = useRef(null)

  useEffect(() => () => controllerRef.current?.abort(), [])

  const busy = mode !== null
  const canSend = input.trim().length > 0 && !busy

  function beginRequest(text) {
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setQuestion(text)
    setAnswer('')
    setError('')
    return controller
  }

  function finishRequest(controller) {
    if (controllerRef.current === controller) {
      controllerRef.current = null
      setMode(null)
    }
  }

  async function handleSend() {
    const text = input.trim()
    if (!text || busy) return

    const controller = beginRequest(text)
    setMode('sync')

    try {
      const content = await postChat(
        [{ role: 'user', content: text }],
        { signal: controller.signal },
      )
      setAnswer(content || '（模型返回了空回答）')
    } catch (err) {
      if (!isAbortError(err)) setError(describeError(err))
    } finally {
      finishRequest(controller)
    }
  }

  async function handleStream() {
    const text = input.trim()
    if (!text || busy) return

    const controller = beginRequest(text)
    setMode('stream')

    try {
      const fullText = await streamChat(
        text,
        (chunk) => setAnswer((prev) => prev + chunk),
        { signal: controller.signal },
      )
      if (!fullText) setAnswer('（模型返回了空回答）')
    } catch (err) {
      if (!isAbortError(err)) setError(describeError(err))
    } finally {
      finishRequest(controller)
    }
  }

  function handleStop() {
    const controller = controllerRef.current
    controllerRef.current = null
    controller?.abort()
    setMode(null)
  }

  function handleKeyDown(event) {
    if (
      event.key !== 'Enter' ||
      event.shiftKey ||
      event.nativeEvent.isComposing
    ) {
      return
    }
    event.preventDefault()
    if (canSend) handleSend()
  }

  return (
    <section className="chat-layout">
      <div className="card chat-card">
        <header className="section-head">
          <div>
            <p className="eyebrow">Chat · 对话</p>
            <h2>和绘本小伙伴聊一聊</h2>
            <p className="muted">
              先试一次性回答，再试逐字流式输出，确认前后端已经打通。
            </p>
          </div>
          <span className="api-hint">接口：{API_BASE_URL || 'Vite 代理'}</span>
        </header>

        <label className="field-label" htmlFor="chat-input">
          你想问什么？
        </label>
        <textarea
          id="chat-input"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="例如：给 4 岁的小朋友讲一个关于勇气的小故事。"
          rows={5}
          maxLength={4000}
          disabled={busy}
        />
        <div className="chat-meta">
          <span>{input.length}/4000</span>
          <span>Enter 发送 · Shift + Enter 换行</span>
        </div>

        <div className="quick-prompts" aria-label="示例问题">
          {QUICK_PROMPTS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              className="chip"
              onClick={() => setInput(prompt)}
              disabled={busy}
            >
              {prompt}
            </button>
          ))}
        </div>

        <div className="chat-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleSend}
            disabled={!canSend}
          >
            {mode === 'sync' ? '发送中…' : '发送（一次性）'}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={handleStream}
            disabled={!canSend}
          >
            {mode === 'stream' ? '流式输出中…' : '流式输出'}
          </button>
          {busy && (
            <button type="button" className="btn btn-ghost" onClick={handleStop}>
              停止
            </button>
          )}
        </div>

        {error && (
          <div className="alert alert-error" role="alert">
            <strong>这次没有成功</strong>
            <span>{error}</span>
          </div>
        )}
      </div>

      <article
        className="card answer-card"
        aria-busy={busy}
        aria-live={mode === 'stream' ? 'off' : 'polite'}
      >
        <header className="section-head">
          <div>
            <p className="eyebrow">Answer</p>
            <h3>回答</h3>
          </div>
          {mode === 'stream' && (
            <span className="stream-badge">
              <span className="pulse-dot" aria-hidden="true" />
              正在逐字生成
            </span>
          )}
          {mode === 'sync' && (
            <span className="stream-badge">正在等待完整回答</span>
          )}
        </header>

        {question && <p className="answer-question">问：{question}</p>}

        {answer ? (
          <p
            className={`answer-text${mode === 'stream' ? ' is-streaming' : ''}`}
          >
            {answer}
            {mode === 'stream' && <span className="caret" aria-hidden="true" />}
          </p>
        ) : (
          <p className="empty-state">
            {busy
              ? '正在等模型开口……'
              : error
                ? '这次没有拿到回答，先看看左侧的错误提示。'
                : '回答会出现在这里。先输入一个问题吧。'}
          </p>
        )}

        {answer && !busy && (
          <p className="answer-footnote">
            本轮接口：{API_BASE_URL || 'Vite 代理'}
          </p>
        )}
      </article>
    </section>
  )
}
