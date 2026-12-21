import type { Workspace } from '../../api/workspace'
import { DraftsTab, LibraryTab, ProposalsTab, ReportsTab } from './closing_parts'
import { Assistant, ChatHistory, type Tab } from './shell'

const ASK = ['Draft a follow-up for the lead I just handed over', 'Outline a proposal for this lead, with no price', 'Suggest an answer to “we need to think about it”']

export function closingTabs(_data: Workspace): Tab[] {
  return [
    { id: 'chat', label: 'Chat', render: () => <ChatHistory agent="closing" /> },
    { id: 'drafts', label: 'Drafts', render: () => <DraftsTab /> },
    { id: 'proposals', label: 'Proposals', render: () => <ProposalsTab /> },
    { id: 'templates', label: 'Templates', render: () => <LibraryTab kind="template" noun="template" field="body" /> },
    { id: 'objections', label: 'Objection answers', render: () => <LibraryTab kind="objection" noun="objection answer" field="answer" /> },
    { id: 'ai', label: 'AI assistant', render: () => <Assistant agent="closing" name="Closing agent" examples={ASK} /> },
    { id: 'reports', label: 'Reports', render: () => <ReportsTab /> },
  ]
}
