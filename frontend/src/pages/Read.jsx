// 阅读页：两种模式——
// 1) 实时生成：上传绘本 PDF，后台跑生成流水线，轮询进度并展示各环节埋点与分镜；
// 2) 样例演示：读取后端公开样图已跑通的 M1/M2 结构化结果（校赛演示用）。
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  getJob,
  getM1Demo,
  getM2Demo,
  isAbortError,
  saveCurrentJob,
  uploadPdf,
} from '../api/client.js'

const STATUS_TEXT = {
  pending: '等待中',
  running: '生成中',
  success: '已完成',
  failed: '失败',
}

const STAGE_TEXT = {
  running: '进行中',
  success: '成功',
  failed: '失败',
  skipped: '跳过',
}

function formatElapsed(seconds) {
  if (seconds === null || seconds === undefined) return '—'
  return seconds < 1 ? `${Math.round(seconds * 1000)}ms` : `${seconds.toFixed(2)}s`
}

function percent(value) {
  return typeof value === 'number' ? `${(value * 100).toFixed(1)}%` : '待测'
}

// ===== 模式一：上传 PDF 实时生成 =====
function LivePipeline() {
  const [fileName, setFileName] = useState('')
  const [jobId, setJobId] = useState('')
  const [job, setJob] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const fileRef = useRef(null)
  const pollRef = useRef(null)
  const controllerRef = useRef(null)

  // 组件卸载时清理轮询和请求
  useEffect(() => {
    return () => {
      if (pollRef.current) clearTimeout(pollRef.current)
      controllerRef.current?.abort()
    }
  }, [])

  function stopPolling() {
    if (pollRef.current) {
      clearTimeout(pollRef.current)
      pollRef.current = null
    }
  }

  function schedulePoll(id) {
    stopPolling()
    pollRef.current = setTimeout(() => pollJob(id), 1000)
  }

  async function pollJob(id) {
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    try {
      const data = await getJob(id, { signal: controller.signal })
      setJob(data)
      if (data.status === 'success' || data.status === 'failed') {
        stopPolling()
        if (data.status === 'failed') {
          setError(data.error || '生成失败，请查看环节报错。')
        }
      } else {
        schedulePoll(id)
      }
    } catch (err) {
      if (!isAbortError(err)) {
        // 单次查询失败不立刻中断，稍后再试一次
        schedulePoll(id)
      }
    }
  }

  async function handleUpload(event) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      setError('只支持 PDF 绘本，请重新选择。')
      return
    }

    stopPolling()
    setError('')
    setJob(null)
    setFileName(file.name)
    setUploading(true)
    const controller = new AbortController()
    controllerRef.current = controller

    try {
      const data = await uploadPdf(file, { signal: controller.signal })
      setJobId(data.job_id)
      saveCurrentJob(data.job_id)
      schedulePoll(data.job_id)
    } catch (err) {
      if (!isAbortError(err)) {
        setError(err?.message || '上传失败，请稍后重试。')
        setFileName('')
      }
    } finally {
      setUploading(false)
    }
  }

  const busy = uploading || (job && job.status === 'running') || (job && job.status === 'pending')
  const finished = job && job.status === 'success'

  return (
    <>
      <header className="card hero">
        <p className="eyebrow">Read · 阅读</p>
        <h2>上传绘本，看它一步步被读懂</h2>
        <p className="lead">
          选一本 PDF 绘本，后台会依次完成理解、分镜、视频占位和交互准备；
          下面能看到每个环节的状态、耗时和用到的模型。
        </p>
        <div className="hero-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => fileRef.current?.click()}
            disabled={busy}
          >
            {uploading ? '上传中…' : '选择 PDF 绘本'}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="application/pdf,.pdf"
            hidden
            onChange={handleUpload}
          />
          {fileName && <span className="placeholder-chip">{fileName}</span>}
        </div>
      </header>

      {error && (
        <div className="alert alert-error" role="alert">
          <strong>这次没有成功</strong>
          <span>{error}</span>
        </div>
      )}

      {job && (
        <article className="card">
          <header className="section-head">
            <div>
              <p className="eyebrow">Job · 任务</p>
              <h3>任务状态</h3>
            </div>
            <span className={`stream-badge stage-${job.status}`}>
              {STATUS_TEXT[job.status] || job.status}
              {job.current_stage && busy ? ` · ${job.current_stage}` : ''}
            </span>
          </header>
          <p className="muted">
            任务编号：{job.job_id} · 总耗时：{formatElapsed(job.total_elapsed_seconds)}
          </p>

          <h4 className="list-title">各环节埋点</h4>
          <ul className="timeline">
            {job.timeline.map((record) => (
              <li key={`${record.stage}-${record.started_at}`} className="timeline-item">
                <span className={`stage-dot stage-${record.status}`} aria-hidden="true" />
                <div className="timeline-body">
                  <div className="timeline-row">
                    <strong>{record.stage}</strong>
                    <span>{STAGE_TEXT[record.status] || record.status}</span>
                    <span className="muted">{formatElapsed(record.elapsed_seconds)}</span>
                  </div>
                  <div className="timeline-meta muted">
                    {[record.provider, record.model].filter(Boolean).join(' / ') || '本地离线'}
                    {record.error ? ` · 报错：${record.error}` : ''}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </article>
      )}

      {finished && (
        <article className="card">
          <header className="section-head">
            <div>
              <p className="eyebrow">Shots · 分镜</p>
              <h3>生成的分镜（共 {job.shots.length} 个镜头）</h3>
            </div>
            <Link className="btn btn-small" to="/touch">
              去触控页互动
            </Link>
          </header>
          <ul className="shot-list">
            {job.shots.map((shot) => (
              <li key={shot.shot_id} className="shot-item">
                <div className="shot-head">
                  <strong>
                    第 {shot.page_no} 页 · {shot.shot_id}
                  </strong>
                  <span className="muted">{formatElapsed(shot.duration_seconds)}</span>
                </div>
                <p>{shot.narration || '（无旁白）'}</p>
                <p className="muted">
                  场景：{shot.scene || '—'} · 角色：{shot.characters.join('、') || '—'}
                </p>
                {shot.click_targets?.length > 0 && (
                  <p className="muted">
                    可点：
                    {shot.click_targets
                      .map((target) => target.name)
                      .filter(Boolean)
                      .join('、')}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </article>
      )}

      {!job && !error && (
        <article className="card">
          <p className="empty-state">还没有任务。点上面的按钮选一本 PDF 绘本开始。</p>
        </article>
      )}
    </>
  )
}

// ===== 模式二：公开样例的 M1/M2 结果演示 =====
function SampleDemo() {
  const [demo, setDemo] = useState(null)
  const [story, setStory] = useState(null)
  const [error, setError] = useState('')
  const [bookId, setBookId] = useState('official_zh')

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      getM1Demo(bookId, { signal: controller.signal }),
      getM2Demo(bookId, { signal: controller.signal }),
    ])
      .then(([m1Data, m2Data]) => {
        setDemo(m1Data)
        setStory(m2Data)
      })
      .catch((reason) => {
        if (reason?.name !== 'AbortError') {
          setError(reason?.message || 'M1演示数据加载失败')
        }
      })
    return () => controller.abort()
  }, [bookId])

  return (
    <>
      <header className="card hero">
        <p className="eyebrow">Read · 内容理解</p>
        <h2>一页纸，变成可检索的故事</h2>
        <p className="lead">
          已接入官方《一起搭积木吧》和《Going to the Cinema》，跑通 OCR 提字、画面理解、角色识别、图文对应和叙事排序。
          页面展示的是后端读取的真实 PDF 结构化结果，并保留样例书离线兜底。
        </p>
        <div className="hero-actions">
          <div className='book-switch'>
            <button className={`chip${bookId === 'official_zh' ? ' is-active' : ''}`} type='button' onClick={() => setBookId('official_zh')}>《一起搭积木吧》</button>
            <button className={`chip${bookId === 'official_en' ? ' is-active' : ''}`} type='button' onClick={() => setBookId('official_en')}>Going to the Cinema</button>
            <button className={`chip${bookId === 'zh' ? ' is-active' : ''}`} type='button' onClick={() => setBookId('zh')}>样例兜底</button>
          </div>
          <Link className="btn btn-primary" to="/touch">
            继续体验触控
          </Link>
          <Link className="btn btn-ghost" to="/chat">
            用语音问答
          </Link>
          <span className="placeholder-chip">官方绘本 · 本地可演示</span>
        </div>
      </header>

      {error && <div className="backend-banner">{error}</div>}
      {!demo && !error && <div className="card empty-state">正在读取 M1 结果……</div>}

      {demo && (
        <>
          <div className="demo-metrics">
            <article className="card metric-card">
              <strong>{demo.metrics.page_count}</strong>
              <span>页面</span>
            </article>
            <article className="card metric-card">
              <strong>{demo.metrics.character_count}</strong>
              <span>稳定角色</span>
            </article>
            <article className="card metric-card">
              <strong>{percent(demo.metrics.ocr_char_accuracy)}</strong>
              <span>OCR 平均置信度</span>
            </article>
            <article className="card metric-card">
              <strong>{percent(demo.metrics.qa_evidence_hit_rate)}</strong>
              <span>问答证据命中</span>
            </article>
          </div>

          <section className="story-strip card">
            <span className="eyebrow">叙事顺序</span>
            <div className="sequence-row">
              {demo.sequence.map((item, index) => (
                <div className="sequence-node" key={item}>
                  <strong>{item}</strong>
                  <span>{index === demo.sequence.length - 1 ? '结尾' : '下一页'}</span>
                </div>
              ))}
            </div>
          </section>

          <div className="m1-page-grid">
            {demo.pages.map((page) => (
              <article className="card m1-page-card" key={page.page_no}>
                <img
                  className="m1-page-image"
                  src={page.image_url}
                  alt={`公开样图第${page.page_no}页`}
                />
                <div className="m1-page-body">
                  <div className="section-head compact">
                    <h3>{page.narrative_order} · 第 {page.page_no} 页</h3>
                    <span className='stream-badge'>OCR {percent(page.confidence_avg)}{page.hotspots?.length ? ` · ${page.hotspots.length}个可点击标注` : ''}</span>
                  </div>
                  <p><strong>原页文字：</strong>{page.text}</p>
                  <p><strong>画面理解：</strong>{page.summary}</p>
                  <p className="muted">场景：{page.scene?.name || '未识别'}</p>
                  <div className="character-tags">
                    {page.characters.map((character) => (
                      <span className="chip" key={character.visual_instance_id}>
                        {character.name} · {character.visual_instance_id}
                      </span>
                    ))}
                  </div>
                </div>
              </article>
            ))}
          </div>

          {story && (
            <section className="card story-package">
              <div className="section-head">
                <div>
                  <p className="eyebrow">M2故事与分镜</p>
                  <h3>{story.story.title}</h3>
                </div>
                <span className="stream-badge">{story.quality.status}</span>
              </div>
              <p className="lead">{story.story.story_text}</p>
              <div className="shot-timeline">
                {story.story.shots.map((shot) => (
                  <article className="shot-card" key={shot.shot_id}>
                    <strong>{shot.shot_id} · 第{shot.page_no}页</strong>
                    <span>{shot.start}s–{shot.end}s</span>
                    <p>{shot.narration}</p>
                    <p className="muted">{shot.visual_prompt}</p>
                  </article>
                ))}
              </div>
            </section>
          )}

          {demo.qa.length > 0 && <section className='card sample-qa'>
            <p className='eyebrow'>样例问答 · 有证据再回答</p>
            {demo.qa.map((item) => (
              <div className="sample-qa-row" key={item.query}>
                <strong>{item.query}</strong>
                <p>{item.answer}</p>
                <span className="muted">
                  证据页：{item.evidence_pages.join('、')} · 置信度 {percent(item.confidence)}
                </span>
              </div>
            ))}
            <p className='muted'>{demo.notice}</p>
          </section>}
        </>
      )}
    </>
  )
}

export default function Read() {
  const [mode, setMode] = useState('live')

  return (
    <section className="page-stack">
      <div className="mode-switch" role="tablist" aria-label="阅读页模式切换">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'live'}
          className={`btn btn-small ${mode === 'live' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => setMode('live')}
        >
          实时生成
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'demo'}
          className={`btn btn-small ${mode === 'demo' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => setMode('demo')}
        >
          样例演示
        </button>
      </div>

      {mode === 'live' ? <LivePipeline /> : <SampleDemo />}
    </section>
  )
}
