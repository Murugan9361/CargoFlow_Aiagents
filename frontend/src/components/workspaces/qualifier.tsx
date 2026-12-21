import type { Workspace } from '../../api/workspace'
import type { Tab } from './shell'
import { AssistantTab, ChatTab, HistoryTab, ReportsTab, RulesTab, ScoredTab, ScorecardTab } from './qualifier_screens'

const ASK = ['Explain a score', 'Find leads near the hand-over score', 'Draft a scorecard change']

export function qualifierTabs(_data: Workspace): Tab[] {
  return [
    { id: 'chat', label: 'Chat', render: () => <ChatTab /> },
    { id: 'scored', label: 'Scored leads', render: () => <ScoredTab /> },
    { id: 'history', label: 'Score history', render: () => <HistoryTab /> },
    { id: 'scorecard', label: 'Scorecard', render: () => <ScorecardTab /> },
    { id: 'rules', label: 'Routing rules', render: () => <RulesTab /> },
    { id: 'ai', label: 'AI assistant', render: () => <AssistantTab examples={ASK} /> },
    { id: 'reports', label: 'Reports', render: () => <ReportsTab /> },
  ]
}
