import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  // The project-level .env contains the VITE_* settings used by the frontend.
  envDir: '..',
  plugins: [
    tailwindcss(),
    react()
  ],
  server: {
    host: '127.0.0.1',
    port: 3000,
    watch: {
      usePolling: process.env.CHOKIDAR_USEPOLLING === 'true',
    },
    proxy: {
      '/api/observability': {
        target: process.env.OBSERVABILITY_PROXY_TARGET || 'http://localhost:18011',
        changeOrigin: true,
      },
      '/proxy/prometheus': {
        target: process.env.PROMETHEUS_PROXY_TARGET || 'http://localhost:9200',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/proxy\/prometheus/, '')
      },
      '/proxy/loki': {
        target: process.env.LOKI_PROXY_TARGET || 'http://localhost:13300',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/proxy\/loki/, '')
      },
      '/proxy/jaeger': {
        target: process.env.JAEGER_PROXY_TARGET || 'http://localhost:16686',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/proxy\/jaeger/, '')
      },
      '/api/telemetry': {
        target: process.env.TELEMETRY_PROXY_TARGET || 'http://localhost:8787',
        changeOrigin: true
      },
      '/api/anomaly': {
        target: process.env.ANOMALY_PROXY_TARGET || 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api\/anomaly/, '')
      }
    }
  }
})



