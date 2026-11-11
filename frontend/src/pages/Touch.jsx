import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getM1Demo } from '../api/client.js'


export default function Touch() {
  const [demo, setDemo] = useState(null)
  const [selected, setSelected] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    getM1Demo({ signal: controller.signal })
      .then(setDemo)
      .catch((reason) => {
        if (reason?.name !== 'AbortError') {
          setError(reason?.message || '触控演示加载失败')
        }
      })
    return () => controller.abort()
  }, [])

  return (
    <section className='page-stack'>
      <header className='card hero'>
        <p className='eyebrow'>Touch · 点哪讲哪</p>
        <h2>孩子点一下，系统知道指的是谁</h2>
        <p className='lead'>
          点击下方样图体验小目标定位。系统保留候选框与点击坐标，并返回目标、
          置信度和真值重叠率，而不是只显示一个泛泛的物体类别。
        </p>
        <div className='hero-actions'>
          <Link className='btn btn-ghost' to='/read'>返回阅读页</Link>
          <Link className='btn btn-ghost' to='/chat'>继续对话</Link>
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
                <h3>第 {demo.touch.page_no} 页 · 试着点小蘑菇</h3>
              </div>
              <button className='btn btn-primary btn-small' type='button' onClick={() => setSelected(true)}>
                模拟点击
              </button>
            </div>
            <button className='touch-image-button' type='button' onClick={() => setSelected(true)}>
              <img
                className='touch-image'
                src={demo.pages[0].image_url}
                alt='公开绘本触控样图'
              />
              {selected && <img className='touch-overlay' src={demo.touch.overlay_url} alt='触控识别结果' />}
            </button>
            <p className='muted'>当前演示使用固定点击样例，真实设备坐标映射将在联调阶段接入。</p>
          </article>

          <aside className='page-stack'>
            <article className='card result-card'>
              <p className='eyebrow'>识别结果</p>
              {selected ? (
                <>
                  <h3>选中：{demo.touch.target}</h3>
                  <p>边界框：<code>{demo.touch.bbox.join(', ')}</code></p>
                  <p>候选置信度：{(demo.touch.confidence * 100).toFixed(1)}%</p>
                  <p>真值 IoU：{(demo.touch.iou * 100).toFixed(1)}%</p>
                </>
              ) : (
                <p className='empty-state'>点击样图或“模拟点击”，查看实例选择结果。</p>
              )}
            </article>

            <article className='card result-card'>
              <p className='eyebrow'>语音链路</p>
              <p>TTS：{demo.speech.tts_status}</p>
              <p>ASR：{demo.speech.asr_status}</p>
              <p>TTS→ASR 相似度：{(demo.speech.similarity * 100).toFixed(1)}%</p>
              <p className='muted'>语音这里是样张验证结果，问答接入仍以对话页为主。</p>
            </article>
          </aside>
        </div>
      )}
    </section>
  )
}
