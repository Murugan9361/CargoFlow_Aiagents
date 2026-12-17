import type { Evidence, EvidenceField, Mode } from '../api/research'

const RESULT_BADGES: Record<string, [className: string, label: string]> = {
  Enriched: ['pill', '✓ Verified'],
  'Needs review': ['pill warn', 'Needs review'],
  Duplicate: ['pill off', 'Duplicate'],
}

export function VerificationBadge({ mode, result }: { mode: Mode; result: string }) {
  if (mode === 'mock') return <span className="pill warn">Mock, not real</span>
  const [className, label] = RESULT_BADGES[result] ?? ['pill warn', 'Unverified']
  return <span className={className}>{label}</span>
}

const FIELDS = [
  ['company_name', 'Company name'],
  ['website', 'Website'],
  ['location', 'Location'],
  ['address', 'Address'],
  ['business_type', 'Business type'],
  ['email', 'Business email'],
  ['phone', 'Business phone'],
] as const

const STATUS_BADGES: Record<EvidenceField['status'], [className: string, label: string]> = {
  verified: ['pill', 'Verified'],
  unverified: ['pill warn', 'Unverified'],
  not_found: ['pill off', 'Not found'],
}

/** Source addresses come from the web, so only ordinary web links are made clickable. */
export function safeLink(url: string | null | undefined): string | null {
  try {
    const parsed = new URL(url ?? '')
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null
  } catch {
    return null
  }
}

export function EvidencePanel({ evidence }: { evidence: Evidence }) {
  return (
    <dl className="evidence">
      {FIELDS.map(([key, label]) => {
        const field: EvidenceField = evidence.fields?.[key] ?? {
          status: 'not_found',
          value: null,
          source_url: null,
        }
        const [className, status] = STATUS_BADGES[field.status] ?? STATUS_BADGES.unverified
        const link = safeLink(field.source_url)
        return (
          <div key={key}>
            <dt>{label}</dt>
            <dd>
              {field.value ?? '—'}
              {field.quote && <small className="stamp">“{field.quote}”</small>}
            </dd>
            <span>
              <span className={className}>{status}</span>
            </span>
            <span className="small">
              {link && (
                <a
                  href={link}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Source for ${label.toLowerCase()}`}
                >
                  Source ↗
                </a>
              )}
            </span>
          </div>
        )
      })}
    </dl>
  )
}
