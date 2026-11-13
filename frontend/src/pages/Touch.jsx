// 触控页：选定任务后，做基于绘本的文字问答和对象触控，保留多轮记录。
import { useEffect, useRef, useState } from 'react'
import {
  askJob,
  getCurrentJob,
  isAbortError,
  saveCurrentJob,
  tapJob,
} from '../api/client.js'

export default function Touch() {
  const [jobId, setJobId] = useState(() => getCurrentJob())
  const [jobInput, setJobInput] = useState('')
  const [askInput, setAskInput] = useState('')
  const [asking, setAsking] = useState(false)
  const [askRecords, setAskRecords] = useState([])
  const [tapTarget, setTapTarget] = useState('')
  const [tapPage, setTapPage] = useState('')
  const [tapping, setTapping] = useState(false)
  const [tapResult, setTapResult] = useState(null)
  const [error, setError] = useState('')
  const controllerRef = useRef(null)

  useEffect(() => () => controllerRef.current?.abort(), [])

  function describeError(err) {
    if (err?.status === 404) return '找不到这个任务，先去阅读页上传绘本，或核对任务编号。'
    if (err?.status === 409) return '绘本还没理解完成，等任务跑完再互动。'
    return err?.message || '请求失败，请稍后重试。'
  }

  function applyJob() {
    const id = jobInput.trim()
    if (!id) return
    setJobId(id)
    saveCurrentJob(id)
    setAskRecords([])
    setTapResult(null)
    setError('')
    setJobInput('')
  }

  async function handleAsk() {
    const query = askInput.trim()
    if (!query || asking || !jobId) return
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setAsking(true)
    setError('')
    try {
      const data = await askJob(jobId, query, { signal: controller.signal })
      setAskRecords((prev) => [
        ...prev,
        {
          query,
          answer: data.answer,
          evidence_pages: data.evidence_pages,
          confidence: data.confidence,
          blocked: data.blocked_categories,
        },
      ])
      setAskInput('')
    } catch (err) {
      if (!isAbortError(err)) setError(describeError(err))
    } finally {
      setAsking(false)
    }
  }

  async function handleTap() {
    const target = tapTarget.trim()
    if (!target || tapping || !jobId) return
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setTapping(true)
    setError('')
    const page = tapPage === '' ? null : Number(tapPage)
    try {
      const data = await tapJob(jobId, target, page, { signal: controller.signal })
      setTapResult(data)
    } catch (err) {
      if (!isAbortError(err)) setError(describeError(err))
    } finally {
      setTapping(false)
    }
  }

  return (
    <section className="page-stack">
      <header className="card hero">
        <p className="eyebrow">Touch · 触控</p>
        <h2>向绘本提问、点一点画面里的东西</h2>
        <p className="lead">
          先确认当前任务，再用文字问它问题，或输入角色/物品名称查看信息。
          问答基于绘本证据，答不上会老实说没找到，输出前还会过儿童内容安全检查。
        </p>
      </header>

      <article className="card">
        <label className="field-label" htmlFor="job-input">
          当前任务编号
        </label>
        <div className="inline-form">
          <input
            id="job-input"
            className="text-input"
            value={jobInput}
            onChange={(event) => setJobInput(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && applyJob()}
            placeholder={jobId || '输入任务编号，例如 job_xxxx'}
          />
          <button type="button" className="btn btn-secondary" onClick={applyJob}>
            切换任务
          </button>
        </div>
        {jobId && <p className="muted">正在使用：{jobId}</p>}
      </article>

      {error && (
        <div className="alert alert-error" role="alert">
          <strong>这次没有成功</strong>
          <span>{error}</span>
        </div>
      )}

      <article className="card">
        <header className="section-head">
          <div>
            <p className="eyebrow">Ask · 问答</p>
            <h3>问它一个问题</h3>
          </div>
        </header>

        <div className="inline-form">
          <input
            className="text-input"
            value={askInput}
            onChange={(event) => setAskInput(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && handleAsk()}
            placeholder="例如：小松鼠在哪里？"
            maxLength={400}
            disabled={!jobId || asking}
          />
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleAsk}
            disabled={!jobId || !askInput.trim() || asking}
          >
            {asking ? '提问中…' : '提问'}
          </button>
        </div>

        <ul className="message-list">
          {askRecords.map((record, index) => (
            <li key={index} className="message-item">
              <p className="message-query">问：{record.query}</p>
              <p className="message-answer">答：{record.answer}</p>
              <p className="muted">
                证据页：{record.evidence_pages.length ? record.evidence_pages.join('、') : '无'}
                {' · '}置信度：{record.confidence}
                {record.blocked ? ` · 安全拦截：${record.blocked.join('、')}` : ''}
              </p>
            </li>
          ))}
          {askRecords.length === 0 && (
            <li className="empty-state">还没有对话，先问一个问题吧。</li>
          )}
        </ul>
      </article>

      <article className="card">
        <header className="section-head">
          <div>
            <p className="eyebrow">Tap · 触控</p>
            <h3>点一个角色或物品</h3>
          </div>
        </header>

        <div className="inline-form">
          <input
            className="text-input"
            value={tapTarget}
            onChange={(event) => setTapTarget(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && handleTap()}
            placeholder="对象名称，例如：小蘑菇"
            disabled={!jobId || tapping}
          />
          <input
            className="text-input text-input-small"
            value={tapPage}
            onChange={(event) => setTapPage(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && handleTap()}
            placeholder="页码(可空)"
            type="number"
            min="1"
            disabled={!jobId || tapping}
          />
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleTap}
            disabled={!jobId || !tapTarget.trim() || tapping}
          >
            {tapping ? '查询中…' : '查看'}
          </button>
        </div>

        {tapResult && (
          <div className="tap-result">
            <p>
              <strong>{tapResult.target}</strong>
              {tapResult.kind ? ` · 类型：${tapResult.kind}` : ''}
              {tapResult.page_no ? ` · 第 ${tapResult.page_no} 页` : ''}
            </p>
            <p>{tapResult.info}</p>
            <p className="muted">
              坐标：{tapResult.bbox ? tapResult.bbox.join(',') : '无坐标'}
              {tapResult.blocked_categories
                ? ` · 安全拦截：${tapResult.blocked_categories.join('、')}`
                : ''}
            </p>
          </div>
        )}
      </article>
    </section>
  )
}
