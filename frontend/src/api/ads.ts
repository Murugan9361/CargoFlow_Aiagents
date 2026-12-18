/** Data for the Ad Agent page: the ad-agent service through the gateway, or mock data. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { mockAds } from '../mocks/ads'
import { gateway } from './client'
import { USE_MOCKS } from './config'

export interface AdCategory {
  id: string
  direction: 'import' | 'export' | 'both'
  name: string
  products: string[]
  mode: 'sea' | 'air' | 'both'
  handling_notes: string
}

export interface LocalisedCopy {
  primary_text: string
  headline: string
  cta: string
}

export interface AdDraft {
  id: number
  category_id: string
  /** null means the ad covers the whole category. */
  product: string | null
  status: 'draft' | 'approved' | 'rejected'
  copy_source: 'mock' | 'live'
  content: { english: LocalisedCopy; tamil: LocalisedCopy; hindi: LocalisedCopy; image_brief: string }
}

export type NewDraft = Pick<AdDraft, 'category_id' | 'product'>
export type Decision = { id: number; action: 'approve' | 'reject' }

const base = '/api/ad'
/** Writing copy waits on Claude, so it gets as long as the gateway's proxy allows. */
const GENERATE_TIMEOUT_MS = 15_000

export function useMockMode(): boolean {
  const session = useSession()
  return USE_MOCKS && session?.mode !== 'gateway'
}

export function useCategories() {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['ads', 'categories', mock],
    queryFn: () => (mock ? mockAds.categories() : gateway.pending<AdCategory[]>(`${base}/categories`)),
  })
}

export function useDrafts() {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['ads', 'drafts', mock],
    queryFn: () => (mock ? mockAds.drafts() : gateway.pending<AdDraft[]>(`${base}/drafts`)),
  })
}

export function useGenerateDraft() {
  const mock = useMockMode()
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: NewDraft) =>
      mock
        ? mockAds.create(body)
        : gateway.send<AdDraft>('POST', `${base}/drafts`, body, GENERATE_TIMEOUT_MS),
    onSettled: () => client.invalidateQueries({ queryKey: ['ads', 'drafts'] }),
  })
}

export function useDecideDraft() {
  const mock = useMockMode()
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, action }: Decision) =>
      mock ? mockAds.decide(id, action) : gateway.send<AdDraft>('POST', `${base}/drafts/${id}/${action}`),
    onSettled: () => client.invalidateQueries({ queryKey: ['ads', 'drafts'] }),
  })
}
