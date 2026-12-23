/** The Connect page: logging in to Instagram, and posting an approved ad (a dry run unless real posting is switched on). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { gateway } from './client'
import type { Language } from './studio'

const base = '/api/ad/studio/connect/instagram'

/** Sends the whole page to another address. A function of its own so a test can watch it. */
export const redirect = { to: (url: string) => window.location.assign(url) }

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
}

export interface InstagramAccount {
  account_id: string
  username: string
  /** The account's display name. */
  name: string
  /** An https address on Meta's servers, or null. */
  avatar_url: string | null
  page_name: string
  connected_by: string
  connected_at: string
}

export interface InstagramStatus {
  /** META_APP_ID and META_APP_SECRET are set. */
  configured: boolean
  missing: string[]
  connected: boolean
  account: InstagramAccount | null
  username: string | null
  linked_page: string | null
  /** The address to register in the Meta app. */
  redirect_uri: string
  /** True: a post is only logged. False: it is published to Instagram. */
  dry_run: boolean
  /** What a real post still needs (empty in a dry run). */
  live_problems: string[]
}

export type PostStatus = 'waiting' | 'scheduled' | 'dry_run' | 'posted' | 'failed' | 'cancelled'

export interface InstagramAd {
  ad_id: number
  version_id: number
  product: string
  domain: string
  /** The language of the poster and the first block of the caption. */
  language: Language
  /** What the admin sees: the caption that was posted, or else the written one. */
  caption: string
  /** The caption the app wrote from the approved ad. */
  written: string
  status: PostStatus
  link: string | null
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

/** Asks for the Meta login address. `popup` says the login will run in a popup window, not take over the page. */
export const useInstagramLogin = () =>
  useMutation({
    mutationFn: (popup: boolean) => gateway.send<{ url: string }>('POST', `${base}/login`, { popup }),
  })

function useRefresh() {
  const client = useQueryClient()
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ['connect', 'instagram'] }),
      client.invalidateQueries({ queryKey: ['studio', 'accounts'] }),
      client.invalidateQueries({ queryKey: ['studio', 'ads'] }),
    ])
}

export function useInstagramDisconnect() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: () => gateway.send<InstagramStatus>('DELETE', base),
    onSettled: refresh,
  })
}

/**
 * Posts one approved ad with this caption. Call it only after the admin has confirmed: the request says so,
 * and the server refuses a post that does not. `image` is the poster as a JPEG (base64), needed only for a real post.
 */
export function useInstagramPost() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ versionId, caption, image }: { versionId: number; caption: string; image?: string }) =>
      gateway.send<InstagramAd>(
        'POST',
        `${base}/ads/${versionId}/post`,
        { caption, confirm: true, image },
        90_000,
      ),
    onSettled: refresh,
  })
}
