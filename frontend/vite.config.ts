/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// Ports, the gateway address and the mock switch all come from infra/.env
// (or from the environment, which is how the Docker build gets them).
export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, '../infra', ['FRONTEND_', 'USE_MOCKS'])
  const port = Number(env.FRONTEND_PORT)
  if (command === 'serve' && mode !== 'test' && !port) {
    throw new Error('FRONTEND_PORT is not set. Add it to infra/.env')
  }
  return {
    plugins: [react()],
    define: {
      __USE_MOCKS__: JSON.stringify((env.USE_MOCKS || 'true') === 'true'),
      __GATEWAY_URL__: JSON.stringify(env.FRONTEND_GATEWAY_URL || 'http://localhost:8000'),
    },
    server: { port, strictPort: true },
    preview: { port, strictPort: true },
    test: { environment: 'jsdom' },
  }
})
