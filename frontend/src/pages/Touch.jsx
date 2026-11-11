import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { getM1Demo, postM4Touch } from '../api/client.js'
import { getM4SessionId } from '../utils/session.js'


export default function Touch() {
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
    setBusy(true)
    setError('')
    try {
      const data = await postM4Touch({
        session_id: sessionRef.current,
        page_no: demo.touch.page_no,
        x,
        y,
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
    <section className='page-stack'>
      <header className='card hero'>
        <p className='eyebrow'>Touch · 点哪讲哪</p>
        <h2>真实点击坐标，选择具体实例</h2>
        <p className='lead'>
          点击样图中的小蘑菇或其他目标。前端把浏览器坐标映射回原图，后端返回候选框、
          目标得分和候选歧义信息。
        </p>
        <div className='hero-actions'>
          <Link className='btn btn-ghost' to='/read'>返回阅读页</Link>
          <Link className='btn btn-ghost' to='/chat'>继续语音问答</Link>
        </div>
      </header>

      {error && <div className='backend-banner'>{error}</div>}
      {!demo && !error && <div className='card empty-state'>正在准备触控样图……</div>}

      {demo && (
        <div className='touch-layout'>
          <article className='card touch-stage'>
            <div className='section-head compact'>
              <div>
                <p className='eyebrow'>交互画布</p>
                <h3>第 {demo.touch.page_no} 页 · 直接点击画面目标</h3>
              </div>
              <span className='stream-badge'>{busy ? '识别中…' : '坐标已归一化'}</span>
            </div>
            <button className='touch-image-button' type='button' onClick={handleImageClick} disabled={busy}>
              <img
                ref={imageRef}
                className='touch-image'
                src={demo.pages[0].image_url}
                alt='公开绘本触控样图'
              />
              {overlayStyle() && <span className='touch-box' style={overlayStyle()} />}
            </button>
            <p className='muted'>真实平板接入时复用同一接口；当前样图算法为CPU预研基线。</p>
          </article>

          <aside className='page-stack'>
            <article className='card result-card'>
              <p className='eyebrow'>实例识别</p>
              {result ? (
                <>
                  <h3>{result.target_name || '画面候选对象'}</h3>
                  <p>边界框：<code>{result.selected.bbox.join(', ')}</code></p>
                  <p>点击是否落在候选内：{result.selected.contains_click ? '是' : '否'}</p>
                  <p>候选得分：{(result.selected.score * 100).toFixed(1)}%</p>
                  <p>候选数量：{result.candidates.length}</p>
                  <p className={result.ambiguous ? 'warning-text' : 'muted'}>
                    {result.ambiguous ? '相似候选较多，真实界面应让儿童二次确认。' : '当前候选较明确。'}
                  </p>
                </>
              ) : (
                <p className='empty-state'>请点击画面中的小目标。</p>
              )}
            </article>

            <article className='card result-card'>
              <p className='eyebrow'>语音链路</p>
              <p>TTS：{demo.speech.tts_status}</p>
              <p>ASR：{demo.speech.asr_status}</p>
              <p>TTS→ASR 相似度：{(demo.speech.similarity * 100).toFixed(1)}%</p>
              <p className='muted'>语音提问入口在对话页，识别结果和触控记录会进入同一会话。</p>
            </article>
          </aside>
        </div>
      )}
    </section>
  )
}
