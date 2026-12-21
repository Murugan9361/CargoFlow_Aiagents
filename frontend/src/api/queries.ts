import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mockApi } from '../mocks/api'
import { useSession } from '../auth/session'
import { moveLead } from '../lib/kanban'
import { ApiError, gateway, type AgentHealth } from './client'
import { USE_MOCKS } from './config'
import type { AgentDashboard, Dashboard, Lead, StageId } from './types'
import { fetchWhatsAppDashboard, fetchWhatsAppStats } from './whatsapp'
import { AGENTS } from './agents'

export function useLeads() {
  return useQuery({
    queryKey: ['leads'],
    queryFn: () => (USE_MOCKS ? mockApi.leads() : gateway.pending<Lead[]>('/api/leads')),
  })
}

export function useLead(id: string) {
  return useQuery({
    queryKey: ['leads', id],
    queryFn: () =>
      USE_MOCKS ? mockApi.lead(id) : gateway.pending<Lead>(`/api/leads/${encodeURIComponent(id)}`),
  })
}

export function useDashboard() {
  return useQuery({
    queryKey: ['dashboard'],
    queryFn: () => (USE_MOCKS ? mockApi.dashboard() : gateway.pending<Dashboard>('/api/dashboard')),
  })
}

export function useWhatsAppStats() {
  const session = useSession()
  const live = !(USE_MOCKS && session?.mode !== 'gateway')
  const query = useQuery({
    queryKey: ['whatsapp-stats'],
    enabled: live,
    refetchInterval: 15_000,
    queryFn: fetchWhatsAppStats,
  })
  return { live, query }
}

export function useAgentDashboard(id: string, enabled: boolean) {
  const session = useSession()
  // The WhatsApp Agent has real numbers. A mock session (USE_MOCKS only) has no backend to ask.
  const whatsapp = id === 'whatsapp' && !(USE_MOCKS && session?.mode !== 'gateway')
  return useQuery({
    queryKey: ['agent-dashboard', id, whatsapp],
    enabled,
    refetchInterval: whatsapp ? 15_000 : false,
    queryFn: () => {
      if (whatsapp) return fetchWhatsAppDashboard()
      return USE_MOCKS
        ? mockApi.agentDashboard(id)
        : gateway.pending<AgentDashboard>(`/api/agents/${encodeURIComponent(id)}/dashboard`)
    },
  })
}

export function useMoveLead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, to }: { id: string; to: StageId }) => {
      if (!USE_MOCKS) throw new ApiError('Moving leads is not available from the gateway yet.', 501)
      await mockApi.moveLead(id, to)
    },
    onMutate: ({ id, to }) => {
      if (USE_MOCKS) client.setQueryData<Lead[]>(['leads'], (old) => old && moveLead(old, id, to))
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['leads'] }),
  })
}

export interface AgentsHealth {
  source: 'gateway' | 'mock'
  agents: AgentHealth[]
}

const mockHealth = (): AgentsHealth => ({
  source: 'mock',
  agents: AGENTS.map((a) => ({ service: a.service, healthy: true, ready: true, latency_ms: null })),
})

export function useAgentsHealth() {
  const session = useSession()
  return useQuery({
    queryKey: ['agents-health', session?.mode],
    refetchInterval: 15_000,
    queryFn: async (): Promise<AgentsHealth> => {
      if (USE_MOCKS && session?.mode === 'mock') return mockHealth()
      try {
        return { source: 'gateway', agents: await gateway.agentsHealth() }
      } catch (error) {
        if (USE_MOCKS && error instanceof ApiError && error.gatewayDown) return mockHealth()
        throw error
      }
    },
  })
}
