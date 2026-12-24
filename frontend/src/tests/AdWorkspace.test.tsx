import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import type { Account, Ad, Options } from '../api/studio'
import { AdWorkspace } from '../components/studio/AdWorkspace'

const copy = (language: string) => ({
  headline: `${language} headline`,
  primary_text: `${language} text`,
  cta: `${language} button`,
})

const ad: Ad = {
  ad_id: 7,
  domain: 'electronics',
  product: 'Laptops',
  poster_type: 'product',
  regulated: false,
  versions: [
    {
      version_id: 71,
      number: 1,
      status: 'draft',
      source: 'mock',
      content: {
        best: { name: 'a', english: copy('english'), tamil: copy('tamil'), hindi: copy('hindi') },
        alternates: [],
        languages: ['english', 'tamil', 'hindi'],
        channel_problems: [],
      },
      approved_by: null,
      reject_reason: null,
      approvals: [],
      approvals_needed: 1,
      reviewed: [],
      reviews_needed: [],
      posts: [],
    },
  ],
}

const googleAccount: Account = {
  platform: 'google_business_profile',
  label: 'Google Business Profile',
  name: 'Ad Agent Demo (temporary)',
  account_id: 'PENDING',
  owner_email: 'PENDING',
  status: 'not_verified',
  connected: false,
  credentials_set: false,
  missing: ['GOOGLE_BUSINESS_CLIENT_ID', 'GOOGLE_BUSINESS_CLIENT_SECRET'],
  details: {},
  note: 'To finish connecting, add GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET to infra/.env, then verify the account with Google.',
}

const instagramAccount: Account = {
  platform: 'instagram',
  label: 'Instagram',
  name: 'AD_Agent',
  account_id: 'PENDING',
  owner_email: 'PENDING',
  status: 'not_verified',
  connected: false,
  credentials_set: false,
  missing: ['META_APP_ID', 'META_APP_SECRET'],
  details: { Username: 'ad_agent_demo', 'Linked Facebook Page': 'AD.Agent' },
  note: 'To finish connecting, add META_APP_ID and META_APP_SECRET to infra/.env, then verify the account with Meta.',
}

const options: Options = {
  ui: {
    saved_ads: 'Ads',
    approve: 'Approve',
    edit: 'Edit',
    reject: 'Reject',
    chat_title: 'Ad chat',
    language: 'Language',
  },
  domains: [{ id: 'electronics', name: 'Electronics', status: 'ready', products: ['Laptops'] }],
  poster_types: [],
  sizes: [{ id: 'square', width: 1080, height: 1080 }],
  platforms: [],
}

describe('Ad Agent workspace', { timeout: 15_000 }, () => {
  beforeEach(() => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
      if (path.includes('/options')) return Promise.resolve(options as never)
      if (path.includes('/poster')) return Promise.resolve({ svg: '<svg/>' } as never)
      if (path.includes('/accounts')) return Promise.resolve([googleAccount, instagramAccount] as never)
      return Promise.resolve([ad] as never)
    })
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  const show = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <AdWorkspace />
        </MemoryRouter>
      </QueryClientProvider>,
    )

  it('shows the ad in all three languages on the left and the decision buttons only in the chat', async () => {
    show()
    await openSaved()
    const left = screen.getByRole('region', { name: 'Working area' })
    for (const language of ['english', 'tamil', 'hindi'])
      expect(within(left).getAllByText(`${language} headline`).length).toBe(1)
    expect(within(left).queryByRole('button', { name: 'Approve' })).toBeNull()

    const chat = screen.getByRole('complementary', { name: 'Chat with Ad Agent' })
    for (const name of ['Approve', 'Edit', 'Reject'])
      expect(within(chat).getByRole('button', { name })).toBeTruthy()
  })

  const openSaved = async () =>
    fireEvent.change(await screen.findByRole('combobox', { name: 'Ads' }), { target: { value: '7' } })

  it('starts empty, then fills in the details as the chat learns them', async () => {
    vi.spyOn(gateway, 'send').mockResolvedValue({
      reply: 'Which poster?',
      language: 'english',
      slots: { domain: 'electronics', product: 'Laptops' },
      question: { key: 'poster_type', choices: [] },
    } as never)
    show()
    const left = await screen.findByRole('region', { name: 'Working area' })
    expect(within(left).queryByText('english headline')).toBeNull()
    await ask()
    expect(await within(left).findByText('Laptops')).toBeTruthy()
    expect(within(left).getByText('Electronics')).toBeTruthy()
    expect(within(left).getByText('Waiting for your answer')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
  })

  const ask = async (language = 'All three') => {
    const box = await screen.findByRole('textbox', { name: 'Message Ad Agent' })
    fireEvent.change(box, { target: { value: 'an ad for laptops' } })
    fireEvent.submit(box.closest('form')!)
    fireEvent.click(await screen.findByRole('button', { name: language }))
  }

  it('asks for the language first and builds only that one', async () => {
    const send = vi.spyOn(gateway, 'send').mockReturnValue(new Promise(() => {}) as never)
    show()
    await ask('Tamil')
    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith(
        'POST',
        '/api/ad/studio/chat',
        { message: 'an ad for laptops', ad_id: null, slots: { languages: ['tamil'] } },
        90_000,
      ),
    )
    const steps = screen.getByRole('list', { name: 'Progress' })
    expect(within(steps).getByText('Text: தமிழ்')).toBeTruthy()
    expect(within(steps).queryByText(/English/)).toBeNull()
  })

  it('shows each step while working, then asks for approval', async () => {
    let answer: (value: unknown) => void = () => {}
    vi.spyOn(gateway, 'send').mockReturnValue(new Promise((resolve) => (answer = resolve)) as never)
    show()
    await ask()
    const steps = await screen.findByRole('list', { name: 'Progress' })
    expect(within(steps).getByText('Working')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()

    await vi.waitFor(() => expect(gateway.send).toHaveBeenCalled())
    answer({ reply: 'Created.', language: 'english', slots: {}, ad_id: 7, ad })
    expect(await screen.findByText(/Your ad is ready on the left/)).toBeTruthy()
    expect(within(screen.getByRole('list', { name: 'Progress' })).getAllByText('Done').length).toBe(5)
    expect(screen.getByRole('button', { name: 'Approve' })).toBeTruthy()
  })

  it('marks the text step failed when no ad could be written', async () => {
    vi.spyOn(gateway, 'send').mockResolvedValue({ reply: 'Sorry.', language: 'english', slots: {} } as never)
    show()
    await ask()
    expect(await screen.findByText('Failed')).toBeTruthy()
    expect(screen.queryByText(/Your ad is ready/)).toBeNull()
  })

  it('approves the version shown', async () => {
    const send = vi.spyOn(gateway, 'send').mockResolvedValue(ad as never)
    show()
    await openSaved()
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith('POST', '/api/ad/studio/versions/71/approve', undefined, 90_000),
    )
  })

  it('opens a screen on the left for every menu button without touching the chat', async () => {
    const send = vi.spyOn(gateway, 'send')
    show()
    const menu = await screen.findByRole('list', { name: 'Ad menu' })
    const left = screen.getByRole('region', { name: 'Working area' })
    const buttons = within(menu).getAllByRole('button')
    expect(buttons.length).toBe(9)
    for (const button of buttons) {
      fireEvent.click(button)
      expect(button.getAttribute('aria-pressed')).toBe('true')
      const name = button.textContent!.replace('PLANNED', '')
      expect(within(left).getByRole('heading', { name })).toBeTruthy()
    }
    expect(within(left).getByText(/planned and not built yet/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(send).not.toHaveBeenCalled()
  })

  it('lists each account on the Accounts screen as not connected and not verified, with no secret shown', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Accounts' }))
    const google = await screen.findByRole('region', { name: 'Google Business Profile' })
    expect(within(google).getByText('Ad Agent Demo (temporary)')).toBeTruthy()
    expect(within(google).getByText('Not connected')).toBeTruthy()
    expect(within(google).getByText('Not verified')).toBeTruthy()
    expect(within(google).getByText('Not added yet')).toBeTruthy()
    expect(within(google).getByText(/GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET/)).toBeTruthy()
    const instagram = screen.getByRole('region', { name: 'Instagram' })
    expect(within(instagram).getByText('AD_Agent')).toBeTruthy()
    expect(within(instagram).getByText('ad_agent_demo')).toBeTruthy()
    expect(within(instagram).getByText('AD.Agent')).toBeTruthy()
    expect(within(instagram).getByText('Not connected')).toBeTruthy()
    expect(screen.queryByText(/planned and not built yet/)).toBeNull()
  })

  it('shows an account as Connected once its credentials are added', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
      if (path.includes('/options')) return Promise.resolve(options as never)
      if (path.includes('/accounts'))
        return Promise.resolve([{ ...instagramAccount, connected: true, credentials_set: true, missing: [], note: null }] as never)
      return Promise.resolve([ad] as never)
    })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Accounts' }))
    const card = await screen.findByRole('region', { name: 'Instagram' })
    expect(within(card).getByText('Connected')).toBeTruthy()
    expect(within(card).getByText('Added')).toBeTruthy()
  })

  it('makes an ad from the form, then shows its text', async () => {
    const send = vi.spyOn(gateway, 'send').mockResolvedValue(ad as never)
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Generate AD' }))
    fireEvent.change(screen.getByLabelText('Company name (shown on the poster)'), {
      target: { value: 'Acme Traders' },
    })
    fireEvent.submit(screen.getByRole('form', { name: 'New ad' }))
    expect(await screen.findByRole('heading', { name: 'Build AD text' })).toBeTruthy()
    expect(send).toHaveBeenCalledWith(
      'POST',
      '/api/ad/studio/ads',
      {
        domain: 'electronics',
        product: 'Laptops',
        poster_type: 'product',
        languages: ['english'],
        company_name: 'Acme Traders',
      },
      90_000,
    )
  })
})
