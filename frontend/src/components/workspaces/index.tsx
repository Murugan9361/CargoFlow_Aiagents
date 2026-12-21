import type { Workspace } from '../../api/workspace'
import { analyticsTabs } from './analytics'
import { closingTabs } from './closing'
import { handoffTabs } from './handoff'
import { nurtureTabs } from './nurture'
import { qualifierTabs } from './qualifier'
import type { Tab } from './shell'

export const WORKSPACES: Record<string, (data: Workspace) => Tab[]> = {
  qualifier: qualifierTabs,
  handoff: handoffTabs,
  nurture: nurtureTabs,
  closing: closingTabs,
  analytics: analyticsTabs,
}
export { AgentWorkspace } from './shell'
