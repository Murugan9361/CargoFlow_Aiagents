import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AdStudio } from '../pages/AdStudio'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const copy = { headline: 'Laptops, made simple', primary_text: 'Ask CargoFlow.', cta: 'Ask us' }
const all = { name: 'practical', english: copy, tamil: copy, hindi: copy }
const version = {
  version_id: 5,
  number: 1,
  status: 'draft',
  source: 'mock',
  content: { best: all, alternates: [], languages: ['english', 'tamil', 'hindi'], channel_problems: [] },
  approved_by: null,
  reject_reason: null,
  approvals: [],
  approvals_needed: 1,
  reviewed: [] as string[],
  reviews_needed: ['tamil', 'hindi'],
  posts: [],
}
const keys = ['title', 'subtitle', 'approve', 'send', 'chat_title', 'needs_review', 'platforms', 'mock_label']
const options = {
  ui: Object.fromEntries(keys.map((k) => [k, `ui:${k}`])),
  domains: [{ id: 'electronics', name: 'Electronics', status: 'ready', products: ['Laptops'] }],
  poster_types: [{ id: 'product', name: 'Product' }],
  sizes: [{ id: 'square', width: 1080, height: 1080 }],
  platforms: [{ id: 'facebook', name: 'Facebook Page', connected: false }],
}

function open(patch: Partial<typeof version> = {}) {
  const ad = {
    ad_id: 3,
    domain: 'electronics',
    product: 'Laptops',
    poster_type: 'product',
    regulated: false,
    versions: [{ ...version, ...patch }],
  }
  vi.stubGlobal('fetch', async (url: string) => {
    const body = url.includes('/options')
      ? options
      : url.includes('/poster')
        ? { svg: '<svg xmlns="http://www.w3.org/2000/svg"/>' }
        : url.includes('/chat')
          ? {
              reply: 'Which product?',
              language: 'english',
              slots: {},
              question: { key: 'product', choices: [{ value: 'Laptops', label: 'Laptops choice' }] },
            }
          : [ad]
    return new Response(JSON.stringify(body))
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AdStudio />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('Ad Studio', () => {
  it('shows the text and poster, and blocks approval until the native review', async () => {
    open()
    expect(await screen.findByText('Laptops, made simple')).toBeTruthy()
    expect(await screen.findByRole('img')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'ui:approve' }).hasAttribute('disabled')).toBe(true)
    expect(screen.queryByText('ui:platforms')).toBeNull()
  })

  it('offers the platforms only once approved', async () => {
    open({ status: 'approved', reviewed: ['tamil', 'hindi'] })
    expect(await screen.findByText('ui:platforms')).toBeTruthy()
  })

  it('shows the choices for the one question the chat asks', async () => {
    open()
    fireEvent.change(await screen.findByRole('textbox', { name: 'ui:chat_title' }), {
      target: { value: 'ad' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'ui:send' }))
    expect(await screen.findByRole('button', { name: 'Laptops choice' })).toBeTruthy()
  })
})
