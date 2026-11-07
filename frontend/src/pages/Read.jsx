// 阅读页占位：说明后续绘本识别、讲读生成与亲子共读的产品入口。
import { Link } from 'react-router-dom'

const FEATURES = [
  {
    icon: '📷',
    title: '拍照 / 翻页识别',
    description:
      '用平板摄像头拍下纸质绘本的当前页，识别页码、画面与文字，自动对齐阅读进度。',
  },
  {
    icon: '🧠',
    title: '图文理解',
    description:
      '结合 OCR 与视觉模型，提取角色、场景、情节和情绪，为后续讲读提供结构化素材。',
  },
  {
    icon: '🎙️',
    title: '讲读与提问',
    description:
      '按孩子年龄生成温柔讲解、互动问题和延伸故事，并通过 TTS 朗读出来。',
  },
  {
    icon: '🧩',
    title: '亲子共读任务',
    description:
      '每页给一个小任务或小游戏，读完后给出鼓励，记录今天一起读过的绘本。',
  },
]

export default function Read() {
  return (
    <section className="page-stack">
      <header className="card hero">
        <p className="eyebrow">Read · 阅读</p>
        <h2>把纸质绘本变成会说话的伙伴</h2>
        <p className="lead">
          这里是阅读主流程的占位页。后续会接入拍照/翻页识别、图文理解、讲读生成与朗读；
          当前先用对话页验证前后端链路是否打通。
        </p>
        <div className="hero-actions">
          <Link className="btn btn-primary" to="/chat">
            去对话页试试
          </Link>
          <span className="placeholder-chip">阅读主流程 · 开发中</span>
        </div>
      </header>

      <div className="card-grid">
        {FEATURES.map((feature) => (
          <article className="card feature-card" key={feature.title}>
            <span className="feature-icon" aria-hidden="true">
              {feature.icon}
            </span>
            <h3>{feature.title}</h3>
            <p>{feature.description}</p>
            <span className="placeholder-chip">后续接入</span>
          </article>
        ))}
      </div>
    </section>
  )
}
