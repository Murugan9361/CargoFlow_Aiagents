/** The one lead filter of the WhatsApp page: set by the chat or the search boxes, read by both tables. */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ALL_LEADS, LEAD_FILTER_KEY, type LeadFilter } from './whatsapp'

export function useLeadFilter() {
  const client = useQueryClient()
  const filter = useQuery<LeadFilter>({
    queryKey: LEAD_FILTER_KEY,
    queryFn: () => ALL_LEADS,
    initialData: ALL_LEADS,
    staleTime: Infinity,
    gcTime: Infinity,
  }).data
  const setFilter = (change: Partial<LeadFilter>) =>
    client.setQueryData<LeadFilter>(LEAD_FILTER_KEY, (old) => ({ ...ALL_LEADS, ...old, ...change }))
  return [filter, setFilter] as const
}
