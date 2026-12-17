/** In-memory mock backend. Kanban moves and agent toggles last until the page is reloaded. */
import type { AgentDashboard, Dashboard, Lead, StageId } from '../api/types'
import { agentDashboards } from './agentDashboards'
import { moveLead } from '../lib/kanban'
import { bandFor } from '../lib/score'
import { buildLeads, reachedStep } from './leads'

let leads = buildLeads()

const wait = () => new Promise<void>((resolve) => setTimeout(resolve, 250))

/** For checking loading/empty/error screens: localStorage['cargoflow.mockState']. */
async function simulate(): Promise<'empty' | null> {
  const state = localStorage.getItem('cargoflow.mockState')
  if (state === 'loading') await new Promise<never>(() => {})
  await wait()
  if (state === 'error') throw new Error('Simulated error (cargoflow.mockState = error).')
  return state === 'empty' ? 'empty' : null
}

export const mockApi = {
  async leads(): Promise<Lead[]> {
    return (await simulate()) ? [] : leads
  },
  async lead(id: string): Promise<Lead | null> {
    if (await simulate()) return null
    return leads.find((l) => l.id === id) ?? null
  },
  async moveLead(id: string, to: StageId): Promise<void> {
    leads = moveLead(leads, id, to)
  },
  async agentDashboard(id: string): Promise<AgentDashboard | null> {
    if (await simulate()) return null
    return agentDashboards[id] ?? null
  },
  async dashboard(): Promise<Dashboard | null> {
    if (await simulate()) return null
    const steps = ['Research', 'Outreach', 'WhatsApp', 'Call', 'Qualified', 'Demo']
    const costPerLead = [
      { channel: 'Meta Click-to-WhatsApp', leads: 112, costInr: 140 },
      { channel: 'Google Search', leads: 86, costInr: 215 },
      { channel: 'LinkedIn', leads: 31, costInr: 410 },
    ]
    const adLeads = costPerLead.reduce((s, c) => s + c.leads, 0)
    const cities = [...new Set(leads.map((l) => l.city))]
    return {
      funnel: steps.map((stage, i) => ({
        stage,
        leads: leads.filter((l) => reachedStep(l.pipelineStage) >= i).length,
      })),
      costPerLead,
      demosByWeek: [2, 3, 3, 5, 4, 6, 7, 8].map((demos, i) => ({ week: `W${i + 43}`, demos })),
      byCity: cities.map((city) => ({ city, leads: leads.filter((l) => l.city === city).length })),
      totals: {
        leads: leads.length,
        qualified: leads.filter((l) => bandFor(l.score) === 'qualified').length,
        demos: leads.filter((l) => reachedStep(l.pipelineStage) >= 5).length,
        costPerLeadInr: Math.round(costPerLead.reduce((s, c) => s + c.leads * c.costInr, 0) / adLeads),
      },
    }
  },
}

const sampleRuns = [12, 95, 34, 1, 6, 3, 41, 180, 320, 2880]
const sampleQueues = [0, 2, 7, 3, 1, 5, 0, 12, 0, 0]
const enabled = new Array<boolean>(10).fill(true)

export const mockAgents = {
  lastRun(index: number): string {
    const m = sampleRuns[index] ?? 0
    return m < 60
      ? `${m} min ago`
      : m < 1440
        ? `${Math.round(m / 60)} h ago`
        : `${Math.round(m / 1440)} d ago`
  },
  queueSize: (index: number) => sampleQueues[index] ?? 0,
  isEnabled: (index: number) => enabled[index] ?? true,
  setEnabled(index: number, value: boolean) {
    enabled[index] = value
  },
}
