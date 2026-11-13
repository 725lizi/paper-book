// 阅读页：上传绘本 PDF，后台跑生成流水线，轮询进度并展示各环节埋点与分镜。
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  getJob,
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

export default function Read() {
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
    <section className="page-stack">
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
    </section>
  )
}
