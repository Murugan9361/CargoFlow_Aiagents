import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AdDraft } from '../api/ads'
import { finishedAd } from '../assets/finishedAds'
import { AdAgent, AdPreview } from '../pages/AdAgent'

afterEach(cleanup)

const copy = (word: string) => ({
  primary_text: `${word} text`,
  headline: `${word} headline`,
  cta: `${word} cta`,
})
const draft: AdDraft = {
  id: 7,
  category_id: 'import-electronics',
  product: null,
  status: 'draft',
  copy_source: 'mock',
  content: {
    english: copy('English'),
    tamil: copy('தமிழ்'),
    hindi: copy('हिंदी'),
    image_brief: 'A cargo plane',
  },
}

describe('Ad preview', () => {
  it.each([
    ['english', 'English headline'],
    ['tamil', 'தமிழ் headline'],
    ['hindi', 'हिंदी headline'],
  ] as const)('shows the %s copy', (language, headline) => {
    render(
      <AdPreview
        draft={{ ...draft, category_id: 'no-finished-picture' }}
        language={language}
        onDecide={() => {}}
        busy={false}
      />,
    )
    expect(screen.getByText(headline)).toBeTruthy()
  })

  it.each([
    ['english', null, 'Finished English ad for the whole category'],
    ['tamil', 'Laptops', 'Finished Tamil ad for Laptops'],
  ] as const)('shows the finished %s picture when there is one', (language, product, name) => {
    render(<AdPreview draft={{ ...draft, product }} language={language} onDecide={() => {}} busy={false} />)
    expect(screen.getByRole('img', { name })).toBeTruthy()
  })

  it.each(['english', 'tamil', 'hindi'] as const)(
    'has a finished %s picture for every new company ad',
    (language) => {
      const designs = [
        'The Planet',
        'The Container',
        'The Periodic Table',
        'Departures',
        'The Blockbuster',
        'The Barcode',
        'The Vending Machine',
        'The Chat',
        'The Passport',
        'The Keyboard',
      ]
      for (const product of designs) {
        const view = render(
          <AdPreview
            draft={{ ...draft, category_id: 'all-products', product }}
            language={language}
            onDecide={() => {}}
            busy={false}
          />,
        )
        expect(view.getByRole('img').getAttribute('alt')).toContain(product)
        view.unmount()
      }
    },
  )

  it.each([
    ['Approve', 'approve'],
    ['Reject', 'reject'],
  ])('%s reports the decision', (label, action) => {
    const onDecide = vi.fn()
    render(<AdPreview draft={draft} language="english" onDecide={onDecide} busy={false} />)
    fireEvent.click(screen.getByRole('button', { name: label }))
    expect(onDecide).toHaveBeenCalledWith({ id: 7, action })
  })

  it('a decided ad has no decision buttons', () => {
    render(
      <AdPreview
        draft={{ ...draft, status: 'approved' }}
        language="english"
        onDecide={() => {}}
        busy={false}
      />,
    )
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText('Approved')).toBeTruthy()
  })
})

describe('Ad Agent page', () => {
  it('generates an ad from mock data and approves it', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <AdAgent />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Generate ad' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    expect((await screen.findAllByText('Approved')).length).toBeGreaterThan(0)
  })
})

describe('Ready-made pictures switch', () => {
  it('shows no ready-made picture when USE_LIBRARY_PICTURES is off', () => {
    expect(finishedAd('import-electronics', null, 'english', true)).toBeTruthy()
    expect(finishedAd('import-electronics', null, 'english', false)).toBeUndefined()
  })
})
