// 触控页：两种模式——
// 1) 问答与语义触控：选定任务后做基于绘本的文字问答、按角色/物品名称查看信息，保留多轮记录；
// 2) 坐标点击演示：点击样图，前端把浏览器坐标映射回原图，后端返回候选框/得分/歧义。
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  askJob,
  getCurrentJob,
  getM1Demo,
  isAbortError,
  postM4Touch,
  saveCurrentJob,
  tapJob,
} from '../api/client.js'
import { getM4SessionId } from '../utils/session.js'

// 点击目标后立即暂停正在播放的媒体（对应“点击→视频立即暂停→展示目标信息”）
function pauseMedia() {
  document.querySelectorAll('video, audio').forEach((element) => {
    try {
      if (!element.paused) element.pause()
    } catch {
      // 某些浏览器对未就绪的媒体 pause 会抛错，忽略
    }
  })
}

// ===== 模式一：任务问答 + 语义对象触控 =====
function AskAndTap() {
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
    <>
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
    </>
  )
}

// ===== 模式二：真实坐标点击演示 =====
function CoordinateTouch() {
  const [demo, setDemo] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const imageRef = useRef(null)
  const sessionRef = useRef(getM4SessionId())

  useEffect(() => {
    const controller = new AbortController()
    getM1Demo({ signal: controller.signal })
      .then(setDemo)
      .catch((reason) => {
        if (reason?.name !== 'AbortError') setError(reason?.message || '触控演示加载失败')
      })
    return () => controller.abort()
  }, [])

  async function handleImageClick(event) {
    if (!demo || busy) return
    const image = imageRef.current
    if (!image) return
    const rect = image.getBoundingClientRect()
    const x = ((event.clientX - rect.left) / rect.width) * image.naturalWidth
    const y = ((event.clientY - rect.top) / rect.height) * image.naturalHeight
    // 44 CSS px 的最小触控目标，换算回原图像素作为命中容差
    const hitRadius = Math.max(12, (44 * image.naturalWidth) / Math.max(1, rect.width))
    pauseMedia()
    setBusy(true)
    setError('')
    try {
      const data = await postM4Touch({
        session_id: sessionRef.current,
        page_no: demo.touch.page_no,
        x,
        y,
        hit_radius: hitRadius,
      })
      setResult(data)
    } catch (reason) {
      setError(reason?.message || '点击识别失败')
    } finally {
      setBusy(false)
    }
  }

  function overlayStyle() {
    const bbox = result?.selected?.bbox
    const image = imageRef.current
    if (!bbox || !image?.naturalWidth) return null
    return {
      left: `${(bbox[0] / image.naturalWidth) * 100}%`,
      top: `${(bbox[1] / image.naturalHeight) * 100}%`,
      width: `${((bbox[2] - bbox[0]) / image.naturalWidth) * 100}%`,
      height: `${((bbox[3] - bbox[1]) / image.naturalHeight) * 100}%`,
    }
  }

  return (
    <>
      <header className="card hero">
        <p className="eyebrow">Touch · 点哪讲哪</p>
        <h2>真实点击坐标，选择具体实例</h2>
        <p className="lead">
          点击样图中的小蘑菇或其他目标。前端把浏览器坐标映射回原图，后端返回候选框、
          目标得分和候选歧义信息。
        </p>
        <div className="hero-actions">
          <Link className="btn btn-ghost" to="/read">返回阅读页</Link>
          <Link className="btn btn-ghost" to="/chat">继续语音问答</Link>
        </div>
      </header>

      {error && <div className="backend-banner">{error}</div>}
      {!demo && !error && <div className="card empty-state">正在准备触控样图……</div>}

      {demo && (
        <div className="touch-layout">
          <article className="card touch-stage">
            <div className="section-head compact">
              <div>
                <p className="eyebrow">交互画布</p>
                <h3>第 {demo.touch.page_no} 页 · 直接点击画面目标</h3>
              </div>
              <span className="stream-badge">{busy ? '识别中…' : '坐标已归一化'}</span>
            </div>
            <button className="touch-image-button" type="button" onClick={handleImageClick} disabled={busy}>
              <img
                ref={imageRef}
                className="touch-image"
                src={demo.pages[0].image_url}
                alt="公开绘本触控样图"
              />
              {overlayStyle() && <span className="touch-box" style={overlayStyle()} />}
            </button>
            <p className="muted">真实平板接入时复用同一接口；当前样图算法为CPU预研基线。</p>
          </article>

          <aside className="page-stack">
            <article className="card result-card">
              <p className="eyebrow">实例识别</p>
              {result ? (
                <>
                  <h3>{result.target_name || '画面候选对象'}</h3>
                  <p className={result.hit ? 'muted' : 'warning-text'}>
                    {result.hit ? `已命中（容差 ${Math.round(result.hit_radius)} 像素）` : result.hint}
                  </p>
                  <p>边界框：<code>{result.selected.bbox.join(', ')}</code></p>
                  <p>点击是否落在候选内：{result.selected.contains_click ? '是' : '否'}</p>
                  {result.distance_px !== null && result.distance_px !== undefined && (
                    <p>离候选框：{result.distance_px} 像素</p>
                  )}
                  <p>候选得分：{(result.selected.score * 100).toFixed(1)}%</p>
                  <p>候选数量：{result.candidates.length}</p>
                  <p className={result.ambiguous ? 'warning-text' : 'muted'}>
                    {result.ambiguous ? '相似候选较多，真实界面应让儿童二次确认。' : '当前候选较明确。'}
                  </p>
                  {result.overlay_url && (
                    <p>
                      <a href={result.overlay_url} target='_blank' rel='noreferrer'>
                        查看服务端标注图
                      </a>
                    </p>
                  )}
                </>
              ) : (
                <p className="empty-state">请点击画面中的小目标。</p>
              )}
            </article>

            <article className="card result-card">
              <p className="eyebrow">语音链路</p>
              <p>TTS：{demo.speech.tts_status}</p>
              <p>ASR：{demo.speech.asr_status}</p>
              <p>TTS→ASR 相似度：{(demo.speech.similarity * 100).toFixed(1)}%</p>
              <p className="muted">语音提问入口在对话页，识别结果和触控记录会进入同一会话。</p>
            </article>
          </aside>
        </div>
      )}
    </>
  )
}

export default function Touch() {
  const [mode, setMode] = useState('ask')

  return (
    <section className="page-stack">
      <div className="mode-switch" role="tablist" aria-label="触控页模式切换">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'ask'}
          className={`btn btn-small ${mode === 'ask' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => setMode('ask')}
        >
          问答与语义触控
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'coord'}
          className={`btn btn-small ${mode === 'coord' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => setMode('coord')}
        >
          坐标点击演示
        </button>
      </div>

      {mode === 'ask' ? <AskAndTap /> : <CoordinateTouch />}
    </section>
  )
}
