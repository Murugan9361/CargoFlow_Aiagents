/** Every lead the Ad and Outreach agents sent, with filters. */
import { useState } from 'react'
import { Link } from 'react-router'
import { useLeadFilter } from '../api/leadFilter'
import { matchesSearch } from '../api/whatsapp'
import { consentName, receivedAt, sourceName, useLeadInputs } from '../api/leadInputs'

const SOURCE_TABS = [
  ['all', 'All Leads'],
  ['ad_agent', 'Ad Agent Leads'],
  ['outreach_agent', 'Outreach Agent Leads'],
]
const COLUMNS = [
  'Customer',
  'Phone',
  'Campaign',
  'Source',
  'Context',
  'Email',
  'Product interest',
  'Budget',
  'Timeline',
  'Consent',
  'Received',
]

export function LeadInputs() {
  const query = useLeadInputs()
  const [{ search = '' }, setFilter] = useLeadFilter()
  const [source, setSource] = useState('all')
  const [campaign, setCampaign] = useState('')
  const [consent, setConsent] = useState('')

  const all = query.data ?? []
  const campaigns = [...new Set(all.flatMap((l) => (l.campaign_name ? [l.campaign_name] : [])))].sort()
  const rows = all.filter(
    (l) =>
      matchesSearch(l.name, l.phone, search) &&
      (source === 'all' || l.sources.includes(source)) &&
      (!campaign || l.campaign_name === campaign) &&
      (!consent || consentName(l.consent) === consent),
  )

  return (
    <section className="card" aria-label="Lead Inputs">
      <h3>Lead Inputs ({rows.length})</h3>
      <div className="flowpick">
        <input
          className="input"
          type="search"
          aria-label="Search leads"
          placeholder="Search name or phone"
          value={search}
          onChange={(e) => setFilter({ search: e.target.value })}
        />
        {SOURCE_TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            className={source === value ? 'chip on' : 'chip'}
            aria-pressed={source === value}
            onClick={() => setSource(value)}
          >
            {label}
          </button>
        ))}
        <select
          className="input"
          aria-label="Campaign"
          value={campaign}
          onChange={(e) => setCampaign(e.target.value)}
        >
          <option value="">All campaigns</option>
          {campaigns.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <select
          className="input"
          aria-label="Consent status"
          value={consent}
          onChange={(e) => setConsent(e.target.value)}
        >
          <option value="">Any consent</option>
          <option value="Yes">Consent: Yes</option>
          <option value="No">Consent: No</option>
          <option value="Unknown">Consent: Unknown</option>
        </select>
      </div>
      {query.isError ? (
        <p className="small mut">The lead inputs could not be loaded.</p>
      ) : (
        <div className="tablewrap">
          <table className="tb">
            <thead>
              <tr>
                {COLUMNS.map((c) => (
                  <th key={c} scope="col">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((l) => (
                <tr key={l.id}>
                  <td>
                    <Link to={`/agents/whatsapp/leads/${l.id}`}>{l.name ?? 'Unknown'}</Link>
                  </td>
                  <td>{l.phone}</td>
                  <td>{l.campaign_name ?? '—'}</td>
                  <td>{l.sources.map(sourceName).join(', ')}</td>
                  <td>{l.context ?? '—'}</td>
                  <td>{l.email ?? '—'}</td>
                  <td>{l.product_interest ?? '—'}</td>
                  <td>{l.budget ?? '—'}</td>
                  <td>{l.timeline ?? '—'}</td>
                  <td>{consentName(l.consent)}</td>
                  <td>{receivedAt(l.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {query.data && rows.length === 0 && <p className="small mut">No leads match.</p>}
        </div>
      )}
    </section>
  )
}
