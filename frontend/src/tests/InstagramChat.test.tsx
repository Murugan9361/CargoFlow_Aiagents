import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import type { InstagramDetails, InstagramStatus } from '../api/connect'
import type { Ad, Options } from '../api/studio'
import { AdWorkspace } from '../components/studio/AdWorkspace'

configure({ asyncUtilTimeout: 5000 })

vi.mock('../api/ads', async (original) => ({
  ...(await original<typeof import('../api/ads')>()),
  useMockMode: () => false,
}))

const API = 'http://localhost:8002'
const base = '/api/ad/studio/connect/instagram'
const copy = (language: string) => ({
  headline: `${language} headline`,
  primary_text: `${language} text`,
  cta: `${language} button`,
})

const ad = (status: 'draft' | 'approved'): Ad => ({
  ad_id: 7,
  domain: 'electronics',
  product: 'Laptops',
  poster_type: 'product',
  regulated: false,
  versions: [
    {
      version_id: 71,
      number: 1,
      status,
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
})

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

const ready: InstagramStatus = {
  configured: true,
  missing: [],
  connected: false,
  account: null,
  username: 'ad_agent_demo',
  linked_page: 'AD.Agent',
  redirect_uri: `${API}/oauth/meta/callback`,
  post_mode: 'dry_run',
  dry_run: true,
  live_problems: [],
}
const loggedIn: InstagramStatus = {
  ...ready,
  connected: true,
  account: {
    account_id: 'ig9',
    username: 'ad_agent_demo',
    name: 'AD_Agent',
    avatar_url: null,
    page_name: 'AD.Agent',
    location: null,
    connected_by: 'admin',
    connected_at: '2026-12-23T10:00:00',
  },
}

const details = (language: string, more: Partial<InstagramDetails> = {}): InstagramDetails => ({
  ad_id: 7,
  version_id: 71,
  product: 'Laptops',
  domain: 'electronics',
  languages: ['english', 'tamil', 'hindi'],
  language: language as never,
  caption: `${language} headline\n\n${language} text\n\n${language} button`,
  written: `${language} headline\n\n${language} text\n\n${language} button`,
  suffix: '\n\n#Laptops #Electronics #Laptop',
  hashtags: ['#Laptops', '#Electronics', '#Laptop'],
  link: null,
  alt_text: `Poster for Laptops: ${language} headline`,
  location: null,
  limit: 2200,
  connected: true,
  account: 'AD_Agent',
  dry_run: true,
  live_problems: [],
  status: 'waiting',
  post_id: null,
  post_link: null,
  error: null,
  ...more,
})

function show(statuses: InstagramStatus | InstagramStatus[], saved: Ad = ad('approved')) {
  const queue = [statuses].flat()
  let now = queue[0]!
  vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
    if (path.includes('/options')) return Promise.resolve(options as never)
    if (path.includes('/poster')) return Promise.resolve({ svg: '<svg/>' } as never)
    if (path.includes('/accounts')) return Promise.resolve([] as never)
    const one = /\/versions\/71\?language=(\w+)/.exec(path)
    if (one)
      return Promise.resolve(
        details(one[1]!, { connected: now.connected, account: now.account?.name ?? null }) as never,
      )
    if (path === base) {
      now = (queue.length > 1 ? queue.shift() : queue[0])!
      return Promise.resolve(now as never)
    }
    return Promise.resolve([saved] as never)
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AdWorkspace />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const openSaved = async () =>
  fireEvent.change(await screen.findByRole('combobox', { name: 'Ads' }), { target: { value: '7' } })
const chat = async () => {
  await openSaved()
  return screen.findByRole('region', { name: 'Instagram post' })
}
const popupWindow = () => ({ location: { href: '' }, close: vi.fn() })
const tell = (data: unknown) => fireEvent(window, new MessageEvent('message', { origin: API, data }))
const button = async () => within(await chat()).findByRole('button', { name: 'Connect Instagram' })

describe('Ad Agent post area: Connect Instagram', { timeout: 15_000 }, () => {
  beforeEach(() => {
    vi.spyOn(gateway, 'send').mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('opens Meta login in a popup from the post area and says Connected: <name> once it worked', async () => {
    const popup = popupWindow()
    const open = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    show([ready, loggedIn])
    fireEvent.click(await button())
    expect(open).toHaveBeenCalledWith('about:blank', 'instagram-login', expect.stringContaining('popup'))
    await waitFor(() => expect(popup.location.href).toBe('https://www.facebook.com/dialog'))
    expect(gateway.send).toHaveBeenCalledWith('POST', `${base}/login`, { popup: true })
    tell({ type: 'cargoflow:instagram-login', ok: true, message: 'You can close this window.' })
    expect(await within(await chat()).findByText('Connected: AD_Agent')).toBeTruthy()
    await waitFor(() => expect(popup.close).toHaveBeenCalled())
    expect(within(await chat()).getByRole('button', { name: 'Connect again' })).toBeTruthy()
  })

  it('shows a clear message when the account is not a Business or Creator account', async () => {
    vi.spyOn(window, 'open').mockReturnValue(popupWindow() as unknown as Window)
    show(ready)
    fireEvent.click(await button())
    await within(await chat()).findByRole('button', { name: 'Waiting for the login…' })
    const message = 'The Facebook Page AD.Agent has no Business or Creator Instagram account linked to it.'
    tell({ type: 'cargoflow:instagram-login', ok: false, message })
    expect((await within(await chat()).findByRole('alert')).textContent).toBe(message)
    expect(within(await chat()).queryByText(/^Connected:/)).toBeNull()
    expect(within(await chat()).getByRole('button', { name: 'Connect Instagram' })).toBeTruthy()
  })

  it('keeps the button off, and says what to add, until the Meta app is set up', async () => {
    show({ ...ready, configured: false, missing: ['META_APP_ID', 'META_APP_SECRET'] })
    expect((await button()).hasAttribute('disabled')).toBe(true)
    expect(within(await chat()).getByText(/META_APP_ID and META_APP_SECRET/)).toBeTruthy()
  })
})

describe('Ad Agent left panel: the Instagram post', { timeout: 15_000 }, () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })
  it('shows the caption, hashtags, link, location and alt text of an approved ad before posting', async () => {
    show(loggedIn)
    await openSaved()
    const left = screen.getByRole('region', { name: 'Working area' })
    const post = await within(left).findByRole('region', { name: 'Instagram post' })
    expect(((await within(post).findByLabelText('Caption')) as HTMLTextAreaElement).value).toContain(
      'english headline',
    )
    for (const tag of ['#Laptops', '#Electronics', '#Laptop'])
      expect(within(post).getByText(tag)).toBeTruthy()
    expect(within(post).getByText(/None \(the approved ad has no link\)/)).toBeTruthy()
    expect(within(post).getByText(/None \(the Page has no location/)).toBeTruthy()
    expect(within(post).getByText('Poster for Laptops: english headline')).toBeTruthy()
  })

  it('does not show it before the ad is approved', async () => {
    show(loggedIn, ad('draft'))
    await openSaved()
    await screen.findAllByText('english headline')
    expect(screen.queryByRole('region', { name: 'Instagram post' })).toBeNull()
  })

  it('shows the wording of the language chosen in the chat', async () => {
    show(loggedIn)
    await openSaved()
    fireEvent.click(await screen.findByRole('button', { name: 'தமிழ்' }))
    const caption = (await screen.findByLabelText('Caption')) as HTMLTextAreaElement
    await waitFor(() => expect(caption.value).toContain('tamil headline'))
  })

  it('posts once confirmed, and shows the post id', async () => {
    const send = vi
      .spyOn(gateway, 'send')
      .mockResolvedValue(details('english', { status: 'dry_run', post_id: 'dry-run-1' }) as never)
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    show(loggedIn)
    await openSaved()
    const post = await screen.findByRole('region', { name: 'Instagram post' })
    const go = await within(post).findByRole('button', { name: 'Post' })
    await waitFor(() => expect(go.hasAttribute('disabled')).toBe(false))
    fireEvent.click(go)
    await waitFor(() =>
      expect(send).toHaveBeenCalledWith(
        'POST',
        `${base}/versions/71/post`,
        expect.objectContaining({ language: 'english', confirm: true }),
        90_000,
      ),
    )
    expect(await within(post).findByText(/Post ID: dry-run-1/)).toBeTruthy()
  })

  it('keeps Post off, and says why, when Instagram is not connected', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
      if (path.includes('/options')) return Promise.resolve(options as never)
      if (path.includes('/poster')) return Promise.resolve({ svg: '<svg/>' } as never)
      if (path.includes('/accounts')) return Promise.resolve([] as never)
      if (path.includes('/versions/71?'))
        return Promise.resolve(details('english', { connected: false, account: null }) as never)
      if (path === base) return Promise.resolve(ready as never)
      return Promise.resolve([ad('approved')] as never)
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <AdWorkspace />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await openSaved()
    const post = await screen.findByRole('region', { name: 'Instagram post' })
    expect(await within(post).findByText(/Instagram is not connected/)).toBeTruthy()
    expect(within(post).getByRole('button', { name: 'Post' }).hasAttribute('disabled')).toBe(true)
  })

  it('has a Post menu screen with the Connect Instagram button and the post details', async () => {
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Post' }))
    const post = await screen.findByRole('region', { name: 'Instagram post' })
    expect(await within(post).findByRole('button', { name: 'Connect Instagram' })).toBeTruthy()
    expect((await within(post).findByLabelText('Caption')) as HTMLTextAreaElement).toBeTruthy()
    expect(screen.queryByText(/planned and not built yet/)).toBeNull()
  })

  it('asks to approve an ad first when none is approved', async () => {
    show(ready, ad('draft'))
    fireEvent.click(await screen.findByRole('button', { name: 'Post' }))
    expect(await screen.findByText(/No ad is approved yet/)).toBeTruthy()
  })

  it('still offers Connect Instagram when a dry run of the ad was logged before', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
      if (path.includes('/options')) return Promise.resolve(options as never)
      if (path.includes('/poster')) return Promise.resolve({ svg: '<svg/>' } as never)
      if (path.includes('/accounts')) return Promise.resolve([] as never)
      if (path.includes('/versions/71?'))
        return Promise.resolve(
          details('english', {
            connected: false,
            account: null,
            status: 'dry_run',
            post_id: 'dry-run-1',
          }) as never,
        )
      if (path === base) return Promise.resolve(ready as never)
      return Promise.resolve([ad('approved')] as never)
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <AdWorkspace />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await openSaved()
    const post = await screen.findByRole('region', { name: 'Instagram post' })
    expect(await within(post).findByRole('button', { name: 'Connect Instagram' })).toBeTruthy()
    expect(within(post).getByText(/Dry run: this post was logged/)).toBeTruthy()
  })
})
