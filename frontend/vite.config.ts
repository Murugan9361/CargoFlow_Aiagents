/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { defineConfig, loadEnv } from 'vite'

// The tests run with the ready-made pictures on, to check them. Ports, the gateway address and the mock switch all come from infra/.env
// (or from the environment, which is how the Docker build gets them).
export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, '../infra', ['FRONTEND_', 'USE_MOCKS', 'USE_LIBRARY_PICTURES'])
  const port = Number(env.FRONTEND_PORT)
  if (command === 'serve' && mode !== 'test' && !port) {
    throw new Error('FRONTEND_PORT is not set. Add it to infra/.env')
  }
  return {
    plugins: [react()],
    // The flow lives in shared/flow so the backend reads the same file.
    resolve: { alias: { '@shared-flow': resolve(import.meta.dirname, '../shared/flow') } },
    define: {
      __USE_MOCKS__: JSON.stringify((env.USE_MOCKS || 'true') === 'true'),
      __USE_LIBRARY_PICTURES__: JSON.stringify(mode === 'test' || env.USE_LIBRARY_PICTURES === 'true'),
      __GATEWAY_URL__: JSON.stringify(env.FRONTEND_GATEWAY_URL || 'http://localhost:8000'),
    },
    server: { port, strictPort: true, fs: { allow: ['..'] } },
    preview: { port, strictPort: true },
    test: { environment: 'jsdom' },
  }
})
