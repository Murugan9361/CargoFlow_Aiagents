import { Navigate, Route, Routes, useLocation } from 'react-router'
import { useSession } from './auth/session'
import { AppShell } from './components/AppShell'
import { AdAgent } from './pages/AdAgent'
import { AdStudio } from './pages/AdStudio'
import { AgentDashboard } from './pages/AgentDashboard'
import { Agents } from './pages/Agents'
import { Connect } from './pages/Connect'
import { Flow } from './pages/Flow'
import { Dashboard } from './pages/Dashboard'
import { LeadDetail } from './pages/LeadDetail'
import { LeadInputDetail } from './pages/LeadInputDetail'
import { Leads } from './pages/Leads'
import { Login } from './pages/Login'
import { OutreachAgent } from './outreach/OutreachAgent'
import { Pipeline } from './pages/Pipeline'
import { Research } from './pages/Research'
import { Approvals, Compliance, Handoffs, KnowledgeBase, Settings } from './pages/Placeholders'

function Protected() {
  const session = useSession()
  const { pathname, search, hash } = useLocation()
  if (!session) return <Navigate to="/login" replace state={{ from: pathname + search + hash }} />
  return <AppShell />
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<Protected />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/leads" element={<Leads />} />
        <Route path="/leads/:id" element={<LeadDetail />} />
        <Route path="/flow" element={<Flow />} />
        <Route path="/pipeline" element={<Pipeline />} />
        <Route path="/agents" element={<Agents />} />
        <Route path="/agents/research" element={<Research />} />
        <Route path="/agents/ad" element={<AdAgent />} />
        <Route path="/agents/whatsapp/leads/:leadId" element={<LeadInputDetail />} />
        <Route path="/agents/outreach" element={<OutreachAgent />} />
        <Route path="/agents/ad/studio" element={<AdStudio />} />
        <Route path="/agents/:id" element={<AgentDashboard />} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/handoffs" element={<Handoffs />} />
        <Route path="/knowledge-base" element={<KnowledgeBase />} />
        <Route path="/compliance" element={<Compliance />} />
        <Route path="/connect" element={<Connect />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
