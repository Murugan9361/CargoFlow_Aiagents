import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { queryDefaults } from './api/retry'
import { App } from './App'
import { rootOptions } from './rootOptions'
import './styles.css'

const queryClient = new QueryClient({ defaultOptions: queryDefaults })

createRoot(document.getElementById('root')!, rootOptions).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
