// 触控页占位：说明后续点读、角色对话、语音问答与儿童安全边界。
import { Link } from 'react-router-dom'

const FEATURES = [
  {
    icon: '👆',
    title: '点读万物',
    description:
      '孩子用手指点画面里的角色或物体，系统识别目标并用简单的话解释它是什么、在做什么。',
  },
  {
    icon: '🎭',
    title: '角色扮演',
    description:
      '和绘本里的角色直接对话，保持角色人设与说话方式，让故事从纸面延伸到孩子身边。',
  },
  {
    icon: '🗣️',
    title: '语音问答',
    description:
      '接入 ASR、对话与 TTS，支持孩子直接用说的方式提问，再听到亲切的语音回答。',
  },
  {
    icon: '🛡️',
    title: '儿童安全边界',
    description:
      '内容审核、家长可控开关与使用时长提醒，保证互动内容适龄、温和、可解释。',
  },
]

export default function Touch() {
  return (
    <section className="page-stack">
      <header className="card hero">
        <p className="eyebrow">Touch · 触控</p>
        <h2>让书页回应孩子的手指</h2>
        <p className="lead">
          这里是触控与语音交互的占位页。后续会接入点读识别、角色对话与语音问答；
          当前先保留页面结构与视觉规范，方便下一步迭代。
        </p>
        <div className="hero-actions">
          <Link className="btn btn-primary" to="/chat">
            先去对话页试试
          </Link>
          <span className="placeholder-chip">触控交互 · 开发中</span>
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
