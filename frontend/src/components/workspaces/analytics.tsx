import type { Workspace } from '../../api/workspace'
import { AbTab, FixTab, FunnelTab, LostTab, SlackTab } from './analytics_views'
import { Assistant, ChatHistory, type Tab } from './shell'

const ASK = ['Where do we lose the most leads?', 'Summarise this week for Slack', 'What should we fix first?']

export function analyticsTabs(_data: Workspace): Tab[] {
  return [
    { id: 'chat', label: 'Chat', render: () => <ChatHistory agent="analytics" /> },
    { id: 'funnel', label: 'Funnel', render: () => <FunnelTab /> },
    { id: 'ab', label: 'A/B results', render: () => <AbTab /> },
    { id: 'lost', label: 'Lost deals', render: () => <LostTab /> },
    { id: 'fixes', label: 'Fix list', render: () => <FixTab /> },
    { id: 'slack', label: 'Slack reports', render: () => <SlackTab /> },
    { id: 'ai', label: 'AI assistant', render: () => <Assistant agent="analytics" name="Analytics agent" examples={ASK} /> },
  ]
}
