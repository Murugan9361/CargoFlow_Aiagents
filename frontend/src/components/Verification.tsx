import type { Evidence, EvidenceField, Mode, VerificationLevel } from '../api/research'

export const LEVELS: Record<VerificationLevel, [className: string, label: string]> = {
  verified: ['pill', '✓ Verified'],
  partial: ['pill warn', 'Partially verified'],
  unverified: ['pill warn', 'Unverified'],
  rejected: ['pill off', 'Rejected'],
}

export function VerificationBadge({ mode, level }: { mode: Mode; level?: VerificationLevel | null }) {
  if (mode === 'mock') return <span className="pill warn">Mock, not real</span>
  const [className, label] = LEVELS[level ?? 'unverified']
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
  verified: ['pill', 'Verified on own website'],
  unverified: ['pill warn', 'Source-listed'],
  not_found: ['pill off', 'Unavailable'],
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
        // Mentioned with no page to point to is weaker than listed by a source.
        const [className, status] =
          field.status === 'unverified' && !field.source_url
            ? ['pill warn', 'Unverified']
            : (STATUS_BADGES[field.status] ?? STATUS_BADGES.unverified)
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
