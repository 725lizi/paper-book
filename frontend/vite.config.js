// Vite 配置：启用 React、固定开发端口 5173，并把 /api 与 /health 代理到后端。
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const DEFAULT_BACKEND = 'http://127.0.0.1:8010'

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
    plugins: [react()],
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
