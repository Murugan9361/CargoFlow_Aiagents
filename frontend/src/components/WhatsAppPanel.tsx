import { Link } from 'react-router'
import { useWhatsAppStats } from '../api/queries'
import { Kpi } from './Kpi'
import { Empty, ErrorState, Loading } from './States'

/** Live WhatsApp Agent numbers on the main Dashboard. The rest of that page is sample data. */
export function WhatsAppPanel() {
  const { live, query } = useWhatsAppStats()
  const s = query.data
  return (
    <section className="card">
      <h3>WhatsApp Agent · live</h3>
      {!live ? (
        <Empty>Sign in with your admin account to see live WhatsApp numbers.</Empty>
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !s ? (
        <Loading />
      ) : (
        <div className="kpis">
          <Kpi label="Messages sent" value={s.messages_sent_7d} note="Last 7 days" />
          <Kpi label="Active chats" value={s.active_chats} note="Waiting for the lead" />
          <Kpi label="Calls requested" value={s.calls_requested} note="Leads who said yes" />
          <Kpi label="With a person" value={s.handoffs} note="Handed off by the agent" />
          <Kpi
            label="Response rate"
            value={s.response_rate === null ? '—' : `${s.response_rate}%`}
            note="Leads who replied"
          />
          <Kpi label="Opt-outs" value={s.opt_outs} note="All time" />
        </div>
      )}
      <Link className="back" to="/agents/whatsapp">
        Open WhatsApp Agent →
      </Link>
    </section>
  )
}
