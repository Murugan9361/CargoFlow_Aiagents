/** Everything the source agents sent about one lead. */
import { Link, useParams } from 'react-router'
import { consentName, receivedAt, sourceName, useLeadInput } from '../api/leadInputs'
import { PageHead } from '../components/PageHead'
import { ErrorState, Loading } from '../components/States'

const label = (key: string) => key.replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase())

function show(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function Facts({ title, facts }: { title: string; facts: [string, unknown][] }) {
  if (facts.length === 0) return null
  return (
    <section className="card">
      <h3>{title}</h3>
      <div className="tablewrap">
        <table className="tb">
          <tbody>
            {facts.map(([key, value]) => (
              <tr key={key}>
                <th scope="row">{label(key)}</th>
                <td>{show(value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function LeadInputDetail() {
  const { leadId } = useParams()
  const query = useLeadInput(leadId ?? '')
  const lead = query.data

  return (
    <>
      <Link className="back" to="/agents/whatsapp">
        ← WhatsApp Agent
      </Link>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        lead && (
          <div className="stack">
            <PageHead title={lead.name ?? lead.phone} subtitle="Lead details from the source agents" />
            <Facts
              title="Lead"
              facts={[
                ['lead_id', lead.lead_id],
                ['phone', lead.phone],
                ['email', lead.email],
                ['original_source', sourceName(lead.original_source)],
                ['sources', lead.sources.map(sourceName).join(', ')],
                ['campaign', lead.campaign_name],
                ['campaign_id', lead.campaign_id],
                ['context', lead.context],
                ['product_interest', lead.product_interest],
                ['requirements', lead.requirements],
                ['budget', lead.budget],
                ['timeline', lead.timeline],
                ['location', lead.location],
                ['language', lead.language],
                ['consent', consentName(lead.consent)],
                ['created', receivedAt(lead.created_at)],
                ['updated', receivedAt(lead.updated_at)],
              ]}
            />
            <Facts title="Advertisement details" facts={Object.entries(lead.details.ad ?? {})} />
            <Facts title="Outreach details" facts={Object.entries(lead.details.outreach ?? {})} />
            <Facts title="Additional information" facts={Object.entries(lead.extra)} />
            {lead.history.map((h, i) => (
              <Facts
                key={i}
                title={`Received from ${sourceName(h.source)} · ${receivedAt(h.received_at)}`}
                facts={Object.entries(h.payload)}
              />
            ))}
          </div>
        )
      )}
    </>
  )
}
