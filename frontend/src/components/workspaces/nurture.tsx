import type { Workspace } from '../../api/workspace'
import { ContentTab, OptOutsTab, RepliesTab, SchedulesTab, useStats } from './nurture_forms'
import { Assistant, ChatHistory, type Tab } from './shell'
import { Bars, Empty, Kpi } from './ui'

const ASK = [
  'Which leads are due a follow-up this week?',
  'Draft a short check-in for a lead who went quiet',
  'Who replied and where did each reply go?',
]

function Reports() {
  const s = useStats().data
  if (!s || s.leads === 0) return <Empty>No nurture data yet.</Empty>
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Leads in Nurture" value={s.leads} note={`${s.active} active, ${s.long_track} on long nurture`} />
        <Kpi label="Messages sent" value={s.sent} note={`${s.waiting_approval} waiting for approval`} />
        <Kpi label="Replies" value={s.replies} note={s.reply_rate === null ? 'nothing sent yet' : `${s.reply_rate}% of sent`} />
        <Kpi label="Opt-outs" value={s.opt_outs} note="stopped for good" />
      </div>
      <div className="grid2">
        <Bars title="Leads by status" rows={s.by_status} />
        <Bars title="Where replies went" rows={s.replies_by_route} />
      </div>
      <p className="small mut">{s.adapter}</p>
    </div>
  )
}

export function nurtureTabs(_data: Workspace): Tab[] {
  return [
    { id: 'chat', label: 'Chat', render: () => <ChatHistory agent="nurture" /> },
    { id: 'schedules', label: 'Schedules', render: () => <SchedulesTab /> },
    { id: 'content', label: 'Content', render: () => <ContentTab /> },
    { id: 'replies', label: 'Replies', render: () => <RepliesTab /> },
    { id: 'optouts', label: 'Opt-outs', render: () => <OptOutsTab /> },
    { id: 'ai', label: 'AI assistant', render: () => <Assistant agent="nurture" name="Nurture agent" examples={ASK} /> },
    { id: 'reports', label: 'Reports', render: () => <Reports /> },
  ]
}
