// Vite 配置：启用 React、固定开发端口 5173，并把 /api 与 /health 代理到后端。
//
// 另外做两件和“现场不踩旧页面”有关的事：
// 1. 每次构建生成一个 BUILD_ID，编译进包里（__APP_VERSION__）；
// 2. 同时在 dist/version.json 写一份，供后端 /api/version 读取。
// 页面启动时会对比这两个版本号，不一致就提示“页面是旧版本，按 Ctrl+F5 刷新”，
// 避免改了代码却在旧标签页里测、还以为是代码没生效。
import fs from 'node:fs'
import path from 'node:path'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const DEFAULT_BACKEND = 'http://127.0.0.1:8010'
const BUILD_ID = new Date().toISOString().replace(/\D/g, '').slice(0, 14)

function versionFilePlugin() {
  return {
    name: 'paper-book-version-file',
    apply: 'build',
    closeBundle() {
      const target = path.resolve(process.cwd(), 'dist', 'version.json')
      fs.mkdirSync(path.dirname(target), { recursive: true })
      fs.writeFileSync(
        target,
        JSON.stringify({ version: BUILD_ID, built_at: new Date().toISOString() }, null, 2),
        'utf8',
      )
    },
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const rawBackend =
    process.env.BACKEND_ORIGIN ||
    env.BACKEND_ORIGIN ||
    env.VITE_BACKEND_ORIGIN ||
    DEFAULT_BACKEND

  // 只接受 http(s) 地址，避免环境变量写错后代理目标不可用。
  const backendOrigin = /^https?:\/\//i.test(rawBackend)
    ? rawBackend.replace(/\/+$/, '')
    : DEFAULT_BACKEND

  const proxy = {
    '/api': {
      target: backendOrigin,
      changeOrigin: true,
    },
    '/health': {
      target: backendOrigin,
      changeOrigin: true,
    },
  }

  return {
    plugins: [react(), versionFilePlugin()],
    define: {
      __APP_VERSION__: JSON.stringify(BUILD_ID),
    },
    server: {
      host: true,
      port: 5173,
      strictPort: true,
      proxy,
    },
    preview: {
      host: true,
      port: 4173,
      strictPort: true,
      proxy,
    },
  }
})