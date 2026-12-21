/**
 * The Outreach Agent's page, at /agents/outreach: one view, the 11 tabs, on live data only, with the Outreach
 * chat beside every tab. It renders inside the app's main area; the header and sidebar stay as they are.
 * The open tab is kept in the URL (?tab=, Dashboard by default).
 */
import { Link } from 'react-router'
import { PageHead } from '../components/PageHead'
import { OutreachDataProvider } from './pipeline/DataContext'
import { PipelineOutreach } from './pipeline/PipelineOutreach'

export function OutreachAgent() {
  return (
    <OutreachDataProvider>
      <div className="outreach">
        <Link className="back" to="/agents">
          ← All agents
        </Link>
        <PageHead
          title="Outreach Agent"
          subtitle="Turns Research Agent data into leads, drafts one email each, sends after a person approves each batch, and routes every reply"
        />
        <PipelineOutreach />
      </div>
    </OutreachDataProvider>
  )
}
