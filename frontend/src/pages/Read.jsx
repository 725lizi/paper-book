import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getM1Demo, getM2Demo } from '../api/client.js'


function percent(value) {
  return typeof value === 'number' ? `${(value * 100).toFixed(1)}%` : '待测'
}

export default function Read() {
  const [demo, setDemo] = useState(null)
  const [story, setStory] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      getM1Demo({ signal: controller.signal }),
      getM2Demo({ signal: controller.signal }),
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
  }, [])

  return (
    <section className='page-stack'>
      <header className='card hero'>
        <p className='eyebrow'>Read · 内容理解</p>
        <h2>一页纸，变成可检索的故事</h2>
        <p className='lead'>
          公开样图已经走通 OCR 提字、画面理解、角色识别、图文对应和叙事排序。
          这不是固定的前端假数据，而是后端读取 M1 的实际结构化结果。
        </p>
        <div className='hero-actions'>
          <Link className='btn btn-primary' to='/touch'>
            继续体验触控
          </Link>
          <Link className='btn btn-ghost' to='/chat'>
            用语音问答
          </Link>
          <span className='placeholder-chip'>校赛演示 · 公开样图</span>
        </div>
      </header>

      {error && <div className='backend-banner'>{error}</div>}
      {!demo && !error && <div className='card empty-state'>正在读取 M1 结果……</div>}

      {demo && (
        <>
          <div className='demo-metrics'>
            <article className='card metric-card'>
              <strong>{demo.metrics.page_count}</strong>
              <span>页面</span>
            </article>
            <article className='card metric-card'>
              <strong>{demo.metrics.character_count}</strong>
              <span>稳定角色</span>
            </article>
            <article className='card metric-card'>
              <strong>{percent(demo.metrics.ocr_char_accuracy)}</strong>
              <span>OCR 字符相似度</span>
            </article>
            <article className='card metric-card'>
              <strong>{percent(demo.metrics.qa_evidence_hit_rate)}</strong>
              <span>问答证据命中</span>
            </article>
          </div>

          <section className='story-strip card'>
            <span className='eyebrow'>叙事顺序</span>
            <div className='sequence-row'>
              {demo.sequence.map((item, index) => (
                <div className='sequence-node' key={item}>
                  <strong>{item}</strong>
                  <span>{index === demo.sequence.length - 1 ? '结尾' : '下一页'}</span>
                </div>
              ))}
            </div>
          </section>

          <div className='m1-page-grid'>
            {demo.pages.map((page) => (
              <article className='card m1-page-card' key={page.page_no}>
                <img
                  className='m1-page-image'
                  src={page.image_url}
                  alt={`公开样图第${page.page_no}页`}
                />
                <div className='m1-page-body'>
                  <div className='section-head compact'>
                    <h3>{page.narrative_order} · 第 {page.page_no} 页</h3>
                    <span className='stream-badge'>OCR {percent(page.confidence_avg)}</span>
                  </div>
                  <p><strong>原页文字：</strong>{page.text}</p>
                  <p><strong>画面理解：</strong>{page.summary}</p>
                  <p className='muted'>场景：{page.scene?.name || '未识别'}</p>
                  <div className='character-tags'>
                    {page.characters.map((character) => (
                      <span className='chip' key={character.visual_instance_id}>
                        {character.name} · {character.visual_instance_id}
                      </span>
                    ))}
                  </div>
                </div>
              </article>
            ))}
          </div>

          {story && (
            <section className='card story-package'>
              <div className='section-head'>
                <div>
                  <p className='eyebrow'>M2故事与分镜</p>
                  <h3>{story.story.title}</h3>
                </div>
                <span className='stream-badge'>{story.quality.status}</span>
              </div>
              <p className='lead'>{story.story.story_text}</p>
              <div className='shot-timeline'>
                {story.story.shots.map((shot) => (
                  <article className='shot-card' key={shot.shot_id}>
                    <strong>{shot.shot_id} · 第{shot.page_no}页</strong>
                    <span>{shot.start}s–{shot.end}s</span>
                    <p>{shot.narration}</p>
                    <p className='muted'>{shot.visual_prompt}</p>
                  </article>
                ))}
              </div>
            </section>
          )}

          <section className='card sample-qa'>
            <p className='eyebrow'>样例问答 · 有证据再回答</p>
            {demo.qa.map((item) => (
              <div className='sample-qa-row' key={item.query}>
                <strong>{item.query}</strong>
                <p>{item.answer}</p>
                <span className='muted'>
                  证据页：{item.evidence_pages.join('、')} · 置信度 {percent(item.confidence)}
                </span>
              </div>
            ))}
            <p className='muted'>{demo.notice}</p>
          </section>
        </>
      )}
    </section>
  )
}
