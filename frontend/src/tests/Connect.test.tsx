import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import {
  picture,
  redirect,
  type InstagramAd,
  type InstagramDetails,
  type InstagramStatus,
} from '../api/connect'
import { Connect } from '../pages/Connect'

// The whole suite runs in parallel, so a page can take longer than the default second to show.
configure({ asyncUtilTimeout: 5000 })

const mockMode = vi.hoisted(() => ({ on: false }))
vi.mock('../api/ads', async (original) => ({
  ...(await original<typeof import('../api/ads')>()),
  useMockMode: () => mockMode.on,
}))

const base = '/api/ad/studio/connect/instagram'
const API = 'http://localhost:8002'
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080"/>'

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
    avatar_url: 'https://scontent.example/ad_agent_demo.jpg',
    page_name: 'AD.Agent',
    location: null,
    connected_by: 'admin',
    connected_at: '2026-12-23T10:00:00',
  },
}
const waiting: InstagramAd = {
  ad_id: 7,
  version_id: 71,
  product: 'Laptops',
  domain: 'electronics',
  languages: ['english', 'tamil'],
  status: 'waiting',
}
const logged: InstagramAd = { ...waiting, ad_id: 8, version_id: 81, product: 'LED panels', status: 'dry_run' }
const detailsOf = (
  ad: InstagramAd,
  status: InstagramStatus,
  more: Partial<InstagramDetails>,
): InstagramDetails => ({
  ad_id: ad.ad_id,
  version_id: ad.version_id,
  product: ad.product,
  domain: ad.domain,
  languages: ad.languages,
  language: 'english',
  caption: 'Fast air freight\n\nShip it',
  written: 'Fast air freight\n\nShip it',
  suffix: '\n\n#Laptops #Electronics #Laptop',
  hashtags: ['#Laptops', '#Electronics', '#Laptop'],
  link: null,
  alt_text: 'Poster for Laptops: Fast air freight',
  location: null,
  limit: 2200,
  connected: status.connected,
  account: status.account?.name ?? null,
  dry_run: status.dry_run,
  live_problems: status.live_problems,
  status: ad.status,
  post_id: null,
  post_link: null,
  error: null,
  ...more,
})

/** Shows the page. `statuses` are what the status request answers in turn (the last one repeats). */
function show(
  statuses: InstagramStatus | InstagramStatus[],
  ads: InstagramAd[] = [waiting],
  url = '/connect',
  more: Partial<InstagramDetails> = {},
) {
  const queue = [statuses].flat()
  const pending = vi.spyOn(gateway, 'pending').mockImplementation((path: string) => {
    if (path === `${base}/ads`) return Promise.resolve(ads as never)
    if (path.includes('/poster?')) return Promise.resolve({ svg: SVG } as never)
    const one = /\/versions\/(\d+)\?language=/.exec(path)
    if (one) {
      const ad = ads.find((a) => a.version_id === Number(one[1]))!
      return Promise.resolve(detailsOf(ad, [statuses].flat().at(-1)!, more) as never)
    }
    return Promise.resolve((queue.length > 1 ? queue.shift() : queue[0]) as never)
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Connect />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return pending
}

const popupWindow = () => ({ location: { href: '' }, close: vi.fn() })
const tell = (data: unknown, origin = API) => fireEvent(window, new MessageEvent('message', { origin, data }))
const loginResult = { type: 'cargoflow:instagram-login', ok: true, message: 'You can close this window.' }

describe('Connect page: logging in', { timeout: 15_000 }, () => {
  beforeEach(() => {
    mockMode.on = false
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('keeps the login button off and says what to add until the Meta app is set up', async () => {
    show({ ...ready, configured: false, missing: ['META_APP_ID', 'META_APP_SECRET'] })
    const panel = await screen.findByRole('region', { name: 'Instagram account' }, { timeout: 5000 })
    expect(within(panel).getByText('Not connected')).toBeTruthy()
    expect(within(panel).getByRole('button', { name: 'Log in to Instagram' }).hasAttribute('disabled')).toBe(
      true,
    )
    expect(within(panel).getByText(/META_APP_ID and META_APP_SECRET/)).toBeTruthy()
    expect(within(panel).getByText(`${API}/oauth/meta/callback`)).toBeTruthy()
  })

  it('opens the Meta login in a popup window, not in the page', async () => {
    const popup = popupWindow()
    const open = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    const send = vi
      .spyOn(gateway, 'send')
      .mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    const go = vi.spyOn(redirect, 'to').mockImplementation(() => {})
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    expect(open).toHaveBeenCalledWith('about:blank', 'instagram-login', expect.stringContaining('popup'))
    await waitFor(() => expect(popup.location.href).toBe('https://www.facebook.com/dialog'))
    expect(send).toHaveBeenCalledWith('POST', `${base}/login`, { popup: true })
    expect(go).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Waiting for the login…' }).hasAttribute('disabled')).toBe(true)
  })

  it('takes over the page instead when the browser blocks the popup', async () => {
    vi.spyOn(window, 'open').mockReturnValue(null)
    const send = vi
      .spyOn(gateway, 'send')
      .mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    const go = vi.spyOn(redirect, 'to').mockImplementation(() => {})
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith('https://www.facebook.com/dialog'))
    expect(send).toHaveBeenCalledWith('POST', `${base}/login`, { popup: false })
  })

  it('shows the account name and picture once the popup says the login worked, and closes the popup', async () => {
    const popup = popupWindow()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    vi.spyOn(gateway, 'send').mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    show([ready, loggedIn])
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    await waitFor(() => expect(popup.location.href).not.toBe(''))
    tell(loginResult)
    const panel = await screen.findByRole('region', { name: 'Instagram account' })
    await waitFor(() => expect(within(panel).getByText('Connected')).toBeTruthy())
    expect(within(panel).getByText('AD_Agent')).toBeTruthy()
    expect(within(panel).getByText('@ad_agent_demo')).toBeTruthy()
    expect(within(panel).getByRole('img', { name: 'AD_Agent profile picture' }).getAttribute('src')).toBe(
      'https://scontent.example/ad_agent_demo.jpg',
    )
    await waitFor(() => expect(popup.close).toHaveBeenCalled())
  })

  it('ignores a message that did not come from the address Meta sends the admin back to', async () => {
    vi.spyOn(window, 'open').mockReturnValue(popupWindow() as unknown as Window)
    vi.spyOn(gateway, 'send').mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    const pending = show([ready, loggedIn])
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    await screen.findByRole('button', { name: 'Waiting for the login…' })
    const asked = () => pending.mock.calls.filter(([path]) => path === base).length
    const before = asked()
    tell(loginResult, 'https://evil.example')
    tell({ type: 'something-else', ok: true })
    await new Promise((resolve) => setTimeout(resolve, 80))
    expect(asked()).toBe(before)
    expect(screen.queryByText('Connected')).toBeNull()
  })

  it('shows why the login failed when the popup says so, and lets the admin try again', async () => {
    vi.spyOn(window, 'open').mockReturnValue(popupWindow() as unknown as Window)
    vi.spyOn(gateway, 'send').mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    await screen.findByRole('button', { name: 'Waiting for the login…' })
    tell({ ...loginResult, ok: false, message: 'The Facebook Page AD.Agent was not found for this login' })
    expect((await screen.findByRole('alert')).textContent).toContain(
      'The Facebook Page AD.Agent was not found',
    )
    expect(screen.getByRole('button', { name: 'Log in to Instagram' }).hasAttribute('disabled')).toBe(false)
  })

  it('can stop waiting for the login', async () => {
    const popup = popupWindow()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    vi.spyOn(gateway, 'send').mockResolvedValue({ url: 'https://www.facebook.com/dialog' } as never)
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(popup.close).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Log in to Instagram' }).hasAttribute('disabled')).toBe(false)
  })

  it('closes the popup and says why when the server will not start the login', async () => {
    const popup = popupWindow()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    vi.spyOn(gateway, 'send').mockRejectedValue(new Error('Add META_APP_ID to infra/.env first'))
    show(ready)
    fireEvent.click(await screen.findByRole('button', { name: 'Log in to Instagram' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Add META_APP_ID')
    expect(popup.close).toHaveBeenCalled()
  })

  it('shows why a login that took over the page failed', async () => {
    show(
      ready,
      [],
      '/connect?error=The%20Facebook%20Page%20AD.Agent%20was%20not%20found%20for%20this%20login',
    )
    expect((await screen.findByRole('alert')).textContent).toContain(
      'The Facebook Page AD.Agent was not found',
    )
  })

  it('logs out on Disconnect', async () => {
    const send = vi.spyOn(gateway, 'send').mockResolvedValue(ready as never)
    show(loggedIn)
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }))
    await waitFor(() => expect(send).toHaveBeenCalledWith('DELETE', base))
  })

  it('explains that the demo login cannot connect anything, and calls nothing', async () => {
    mockMode.on = true
    const pending = show(ready)
    expect(await screen.findByText(/This is the demo login/)).toBeTruthy()
    expect(pending).not.toHaveBeenCalled()
  })
})

describe('Connect page: the caption and the post', { timeout: 15_000 }, () => {
  beforeEach(() => {
    mockMode.on = false
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  const card = async (name = 'Ad 7') => screen.findByRole('listitem', { name }, { timeout: 5000 })
  const caption = async (name = 'Ad 7') =>
    within(await card(name)).findByLabelText('Caption') as Promise<HTMLTextAreaElement>
  const postButton = async (name = 'Ad 7') => {
    const item = await card(name)
    await caption(name)
    await waitFor(() =>
      expect(
        within(item)
          .getByRole('button', { name: /^(Post|Try again)$/ })
          .hasAttribute('disabled'),
      ).toBe(false),
    )
    return within(item).getByRole('button', { name: /^(Post|Try again)$/ })
  }
  const done = (more: Partial<InstagramDetails>) => ({ ...detailsOf(waiting, loggedIn, more) })

  it('shows the poster, the auto-written caption and every detail of the post', async () => {
    show(loggedIn)
    const box = await caption()
    expect(box.value).toBe('Fast air freight\n\nShip it')
    const item = await card()
    expect(within(item).getByRole('img', { name: 'Poster for Laptops' })).toBeTruthy()
    expect(within(item).getByText('Not posted yet')).toBeTruthy()
    expect(within(item).getByText('#Electronics')).toBeTruthy()
    expect(within(item).getByText(/None \(the approved ad has no link\)/)).toBeTruthy()
    expect(within(item).getByText(/None \(the Page has no location/)).toBeTruthy()
    expect(within(item).getByText('Poster for Laptops: Fast air freight')).toBeTruthy()
    expect(within(item).getByText('56 / 2200')).toBeTruthy() // the caption, then the hashtags
  })

  it('lets the caption be edited and put back', async () => {
    show(loggedIn)
    const box = await caption()
    fireEvent.change(box, { target: { value: 'My own words' } })
    expect(box.value).toBe('My own words')
    fireEvent.click(within(await card()).getByRole('button', { name: 'Use the written caption' }))
    expect(box.value).toBe('Fast air freight\n\nShip it')
    expect(within(await card()).queryByRole('button', { name: 'Use the written caption' })).toBeNull()
  })

  it('shows the Pages location, and the link, when there are some', async () => {
    show(loggedIn, [waiting], '/connect', {
      location: { id: 'p2', name: 'AD.Agent, Chennai, India' },
      link: 'https://shop.example/order',
    })
    const item = await card()
    expect(await within(item).findByText('AD.Agent, Chennai, India')).toBeTruthy()
    expect(within(item).getByText('https://shop.example/order')).toBeTruthy()
  })

  it('asks before it posts, and posts nothing if the admin says no', async () => {
    const send = vi.spyOn(gateway, 'send').mockResolvedValue(done({ status: 'dry_run' }) as never)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    show(loggedIn)
    fireEvent.click(await postButton())
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(confirm.mock.calls[0][0]).toContain('Laptops')
    expect(confirm.mock.calls[0][0]).toContain('AD_Agent')
    expect(confirm.mock.calls[0][0]).toContain('dry run')
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(send).not.toHaveBeenCalled()
  })

  it('sends the caption the admin edited, in the language shown, once they have confirmed', async () => {
    const send = vi
      .spyOn(gateway, 'send')
      .mockResolvedValue(done({ status: 'dry_run', post_id: 'dry-run-1' }) as never)
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const draw = vi.spyOn(picture, 'jpeg')
    show(loggedIn)
    fireEvent.change(await caption(), { target: { value: 'Call us today' } })
    fireEvent.click(await postButton())
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1))
    expect(send).toHaveBeenCalledWith(
      'POST',
      `${base}/versions/71/post`,
      { language: 'english', caption: 'Call us today', confirm: true, image: undefined },
      90_000,
    )
    expect(draw).not.toHaveBeenCalled() // a dry run needs no picture
    expect(await within(await card()).findByText(/Dry run: this post was logged/)).toBeTruthy()
    expect(within(await card()).queryByRole('button', { name: 'Post' })).toBeNull()
  })

  it('shows that a dry run was only logged, and cannot be posted again', async () => {
    show(loggedIn, [{ ...waiting, status: 'dry_run' }], '/connect', {
      caption: 'What was logged',
      post_id: 'dry-run-1',
    })
    const box = await caption()
    expect(box.value).toBe('What was logged')
    expect(box.disabled).toBe(true)
    expect(within(await card()).getByText(/Dry run: this post was logged/)).toBeTruthy()
    expect(within(await card()).queryByRole('button', { name: 'Post' })).toBeNull()
  })

  it('draws the poster as a JPEG for a real post and sends it with the caption', async () => {
    const live = { ...loggedIn, dry_run: false, post_mode: 'live' as const }
    const send = vi
      .spyOn(gateway, 'send')
      .mockResolvedValue(done({ status: 'posted', post_id: 'm1' }) as never)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const draw = vi.spyOn(picture, 'jpeg').mockResolvedValue('JPEGDATA')
    show(live)
    fireEvent.click(await postButton())
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1))
    expect(draw).toHaveBeenCalledWith(SVG)
    expect(send).toHaveBeenCalledWith(
      'POST',
      `${base}/versions/71/post`,
      { language: 'english', caption: 'Fast air freight\n\nShip it', confirm: true, image: 'JPEGDATA' },
      90_000,
    )
    expect(confirm.mock.calls[0][0]).toContain('publishes the post to Instagram')
  })

  it('does not post when the poster cannot be drawn, and says so', async () => {
    const send = vi.spyOn(gateway, 'send')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.spyOn(picture, 'jpeg').mockRejectedValue(new Error('The poster could not be drawn'))
    show({ ...loggedIn, dry_run: false })
    fireEvent.click(await postButton())
    expect((await within(await card()).findByRole('alert')).textContent).toBe('The poster could not be drawn')
    expect(send).not.toHaveBeenCalled()
  })

  it('shows the post id and the link to the post that went out', async () => {
    show({ ...loggedIn, dry_run: false }, [{ ...waiting, status: 'posted' }], '/connect', {
      post_id: 'm1',
      post_link: 'https://www.instagram.com/p/POSTED/',
    })
    const link = await within(await card()).findByRole('link', { name: 'View the post on Instagram' })
    expect(link.getAttribute('href')).toBe('https://www.instagram.com/p/POSTED/')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toContain('noopener')
    expect(within(await card()).getByText(/Post ID: m1/)).toBeTruthy()
  })

  it('shows the error of a failed post and offers to try again', async () => {
    show(loggedIn, [{ ...waiting, status: 'failed' }], '/connect', {
      error: 'Instagram refused the post: The image could not be read',
    })
    expect((await within(await card()).findByRole('alert')).textContent).toContain(
      'The image could not be read',
    )
    expect(within(await card()).getByText('Failed')).toBeTruthy()
    expect(within(await card()).getByRole('button', { name: 'Try again' })).toBeTruthy()
  })

  it('tells the admin to connect again when the login has expired', async () => {
    show(loggedIn, [{ ...waiting, status: 'failed' }], '/connect', {
      error: 'Please connect Instagram again',
    })
    expect((await within(await card()).findByRole('alert')).textContent).toBe(
      'Please connect Instagram again',
    )
  })

  it('shows the reason when the server refuses the caption, and clears it when the caption changes', async () => {
    vi.spyOn(gateway, 'send').mockRejectedValue(
      new Error('The caption makes a claim an ad may not make: discount'),
    )
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    show(loggedIn)
    fireEvent.click(await postButton())
    expect((await within(await card()).findByRole('alert')).textContent).toContain('may not make: discount')
    fireEvent.change(await caption(), { target: { value: 'Fast air freight' } })
    await waitFor(() =>
      expect(within(screen.getByRole('listitem', { name: 'Ad 7' })).queryByRole('alert')).toBeNull(),
    )
  })

  it('keeps Post off for an empty or over-long caption', async () => {
    show(loggedIn)
    const box = await caption()
    await postButton()
    fireEvent.change(box, { target: { value: '   ' } })
    expect(
      within(await card())
        .getByRole('button', { name: 'Post' })
        .hasAttribute('disabled'),
    ).toBe(true)
    fireEvent.change(box, { target: { value: 'x'.repeat(2200) } })
    expect(within(await card()).getByText('2231 / 2200')).toBeTruthy() // the hashtags count, too
    expect(
      within(await card())
        .getByRole('button', { name: 'Post' })
        .hasAttribute('disabled'),
    ).toBe(true)
  })

  it('says what a real post still needs, and keeps Post off until then', async () => {
    show({ ...loggedIn, dry_run: false, live_problems: ['PUBLIC_BASE_URL is not set'] })
    const panel = await screen.findByRole('region', { name: 'Instagram account' })
    expect(within(panel).getByRole('alert').textContent).toContain('PUBLIC_BASE_URL is not set')
    await caption()
    expect(
      within(await card())
        .getByRole('button', { name: 'Post' })
        .hasAttribute('disabled'),
    ).toBe(true)
  })

  it('says it is a dry run, and when real posting is on', async () => {
    show(loggedIn)
    expect(await screen.findByText(/Dry run: a post is only logged/)).toBeTruthy()
    expect(screen.getByText(/POST_MODE=live/)).toBeTruthy()
    cleanup()
    show({ ...loggedIn, dry_run: false })
    expect(await screen.findByText(/Real posting is on: a confirmed post is published/)).toBeTruthy()
  })

  it('lists every approved ad and asks to approve one when there is none', async () => {
    show(loggedIn, [waiting, logged])
    expect(await card('Ad 7')).toBeTruthy()
    expect(await card('Ad 8')).toBeTruthy()
    cleanup()
    show(loggedIn, [])
    expect(await screen.findByText(/No ad is approved yet/)).toBeTruthy()
  })

  it('asks to log in before it shows any ad', async () => {
    const pending = show(ready)
    expect(await screen.findByText(/Log in to Instagram to see the approved ads/)).toBeTruthy()
    expect(pending.mock.calls.some(([path]) => path === `${base}/ads`)).toBe(false)
  })
})
