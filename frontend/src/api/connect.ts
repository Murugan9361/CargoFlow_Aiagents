/** Logging in to Instagram, and posting an approved ad (a dry run unless POST_MODE=live is set on the server). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { gateway } from './client'
import type { Language } from './studio'

const base = '/api/ad/studio/connect/instagram'

/** Sends the whole page to another address. A function of its own so a test can watch it. */
export const redirect = { to: (url: string) => window.location.assign(url) }

/** What the admin is told when the saved login no longer works. The server sends exactly this. */
export const EXPIRED = 'Please connect Instagram again'

/** The size Instagram feed posts use (platforms.json), which is also what the poster is drawn at. */
export const POSTER_SIZE = 'square'
const POSTER_PIXELS = 1080

/** Draws the poster (SVG) as a JPEG in the browser, which is the only picture Instagram takes. Returns base64. */
export const picture = {
  jpeg: (svg: string): Promise<string> =>
    new Promise((resolve, reject) => {
      const image = new Image()
      image.onload = () => {
        const canvas = document.createElement('canvas')
        canvas.width = canvas.height = POSTER_PIXELS
        const context = canvas.getContext('2d')
        if (!context) return reject(new Error('This browser cannot draw the picture'))
        context.fillStyle = 'white' // a JPEG has no transparency, so the poster is drawn on white
        context.fillRect(0, 0, POSTER_PIXELS, POSTER_PIXELS)
        context.drawImage(image, 0, 0, POSTER_PIXELS, POSTER_PIXELS)
        resolve(canvas.toDataURL('image/jpeg', 0.92).split(',')[1])
      }
      image.onerror = () => reject(new Error('The poster could not be drawn'))
      image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
    }),
  /** The still poster of a version, in the size Instagram takes. Only a real post needs it. */
  svg: (versionId: number, language: Language) =>
    gateway
      .pending<{ svg: string }>(
        `/api/ad/studio/versions/${versionId}/poster?language=${language}&size=${POSTER_SIZE}&animated=false`,
      )
      .then((poster) => poster.svg),
}

export interface InstagramLocation {
  /** The Page whose location the post is tagged with. */
  id: string
  /** The location as text, for the admin to read. */
  name: string
}

export interface InstagramAccount {
  account_id: string
  username: string
  /** The account's display name. */
  name: string
  /** An https address on Meta's servers, or null. */
  avatar_url: string | null
  page_name: string
  /** The Page's location, or null when the Page has none (a post is then made without a location). */
  location: InstagramLocation | null
  connected_by: string
  connected_at: string
}

export interface InstagramStatus {
  /** INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET are set. */
  configured: boolean
  missing: string[]
  connected: boolean
  account: InstagramAccount | null
  username: string | null
  linked_page: string | null
  /** The address to register in the Instagram settings of the Meta app. */
  redirect_uri: string
  /** What POST_MODE says on the server. */
  post_mode: 'dry_run' | 'live'
  /** True: a post is only logged. False: it is published to Instagram. */
  dry_run: boolean
  /** What a real post still needs (empty in a dry run). */
  live_problems: string[]
}

export type PostStatus = 'waiting' | 'scheduled' | 'posting' | 'dry_run' | 'posted' | 'failed' | 'cancelled'

/** One approved ad that can be posted. Its details come from `useInstagramDetails`. */
export interface InstagramAd {
  ad_id: number
  version_id: number
  product: string
  domain: string
  languages: Language[]
  status: PostStatus
}

/** Everything the post is made of, shown before posting, and how it went after. */
export interface InstagramDetails {
  ad_id: number
  version_id: number
  product: string
  domain: string
  languages: Language[]
  language: Language
  /** The wording the admin may edit (headline, tagline, text and button). After posting: the wording that went out. */
  caption: string
  /** The wording the app wrote from the approved ad. */
  written: string
  /** What is added after the caption: the link and the hashtags. */
  suffix: string
  /** 3 to 5, from the product and the domain. */
  hashtags: string[]
  /** The approved ad's own call-to-action link, or null. */
  link: string | null
  alt_text: string
  /** The Page's location, or null: the post has none. */
  location: InstagramLocation | null
  /** The most characters Instagram takes in the caption, the link and the hashtags together. */
  limit: number
  connected: boolean
  account: string | null
  dry_run: boolean
  live_problems: string[]
  status: PostStatus
  post_id: string | null
  post_link: string | null
  error: string | null
}

/** While `waiting`, the status is asked for again every second and a half: the login runs in another window. */
export const useInstagramStatus = (enabled: boolean, waiting = false) =>
  useQuery({
    queryKey: ['connect', 'instagram'],
    queryFn: () => gateway.pending<InstagramStatus>(base),
    enabled,
    refetchInterval: waiting ? 1500 : false,
  })

export const useInstagramAds = (enabled: boolean) =>
  useQuery({
    queryKey: ['connect', 'instagram', 'ads'],
    queryFn: () => gateway.pending<InstagramAd[]>(`${base}/ads`),
    enabled,
  })

/** The caption, hashtags, link, location and alt text of an approved version, in one language. */
export const useInstagramDetails = (versionId: number, language: Language) =>
  useQuery({
    queryKey: ['connect', 'instagram', 'version', versionId, language],
    queryFn: () => gateway.pending<InstagramDetails>(`${base}/versions/${versionId}?language=${language}`),
  })

/** Asks for the Meta login address. `popup` says the login will run in a popup window, not take over the page. */
export const useInstagramLogin = () =>
  useMutation({
    mutationFn: (popup: boolean) => gateway.send<{ url: string }>('POST', `${base}/login`, { popup }),
  })

/** Asks again for everything Instagram-related that is on screen: the login, the details and the post logs. */
export function useInstagramRefresh() {
  const client = useQueryClient()
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ['connect', 'instagram'] }),
      client.invalidateQueries({ queryKey: ['studio', 'accounts'] }),
      client.invalidateQueries({ queryKey: ['studio', 'ads'] }),
    ])
}

export function useInstagramDisconnect() {
  const refresh = useInstagramRefresh()
  return useMutation({
    mutationFn: () => gateway.send<InstagramStatus>('DELETE', base),
    onSettled: refresh,
  })
}

/**
 * Posts one approved version with this caption, once. Call it only after the admin has confirmed: the request says
 * so, and the server refuses a post that does not. `image` is the poster as a JPEG (base64), needed only for a real post.
 */
export function useInstagramPost() {
  const refresh = useInstagramRefresh()
  return useMutation({
    mutationFn: ({
      versionId,
      language,
      caption,
      image,
    }: {
      versionId: number
      language: Language
      caption: string
      image?: string
    }) =>
      gateway.send<InstagramDetails>(
        'POST',
        `${base}/versions/${versionId}/post`,
        { language, caption, confirm: true, image },
        90_000,
      ),
    onSettled: refresh,
  })
}
