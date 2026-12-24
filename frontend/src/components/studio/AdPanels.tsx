import { useState, type FormEvent } from 'react'
import { useMockMode } from '../../api/ads'
import { useAccounts, useStudioAction, type Ad, type Language, type Options } from '../../api/studio'
import { Segmented } from '../Segmented'
import { Empty, ErrorState, Loading } from '../States'
import { STEPS, type StepId } from './AdSteps'
import { InstagramPost } from './InstagramPost'
import { Poster } from './Poster'
import { Review, Status } from './Review'

const LANGUAGES = [
  { value: 'english', label: 'English' },
  { value: 'tamil', label: 'தமிழ்' },
  { value: 'hindi', label: 'हिन्दी' },
] as const

/** The Post screen: an approved ad, its Instagram details, and the buttons to connect Instagram and post it. */
function PostStep({ ads }: { ads: Ad[] }) {
  const demo = useMockMode()
  const approved = ads.filter((a) => a.versions[0]?.status === 'approved')
  const [adId, setAdId] = useState<number | null>(null)
  const [language, setLanguage] = useState<Language>('english')
  if (demo)
    return <Empty>This is the demo login, so nothing can be posted. Sign in with the admin account.</Empty>
  const ad = approved.find((a) => a.ad_id === adId) ?? approved[0]
  if (!ad) return <Empty>No ad is approved yet. Approve one in the chat, then post it here.</Empty>
  const version = ad.versions[0]!
  const languages = LANGUAGES.filter((l) => version.content.languages.includes(l.value))
  const shown = languages.some((l) => l.value === language) ? language : languages[0]!.value
  return (
    <div className="stack">
      <div className="card filters">
        <label className="field">
          Approved ad
          <select className="input" value={ad.ad_id} onChange={(e) => setAdId(Number(e.target.value))}>
            {approved.map((a) => (
              <option key={a.ad_id} value={a.ad_id}>
                #{a.ad_id} {a.product}
              </option>
            ))}
          </select>
        </label>
        {languages.length > 1 && (
          <Segmented label="Language" options={languages} value={shown} onChange={setLanguage} />
        )}
      </div>
      <InstagramPost
        key={`${version.version_id}-${shown}`}
        versionId={version.version_id}
        language={shown}
        connect
      />
    </div>
  )
}

/** The screen behind each menu button. It keeps its own choices, so the chat is not affected. */
export function AdPanel({
  step,
  ads,
  options,
  onStep,
}: {
  step: StepId
  ads: Ad[]
  options: Options
  onStep: (step: StepId) => void
}) {
  const [adId, setAdId] = useState<number | null>(null)
  const [language, setLanguage] = useState<Language>('english')
  const info = STEPS.find((s) => s.id === step)!
  const ui = options.ui
  const ad = ads.find((a) => a.ad_id === adId) ?? ads[0]
  const version = ad?.versions[0]
  const shown = version?.content.languages.includes(language) ? language : version?.content.languages[0]
  const show = (id: number, next: StepId) => {
    setAdId(id)
    onStep(next)
  }

  let body
  if ('planned' in info) body = <Empty>{info.planned} This is planned and not built yet.</Empty>
  else if (step === 'generate') body = <Generate options={options} onMade={(id) => show(id, 'text')} />
  else if (step === 'accounts') body = <Accounts note={ui.dry_run_note} />
  else if (step === 'post') body = <PostStep ads={ads} />
  else if (!ad || !version || !shown) body = <Empty>No ads yet. Make one with Generate AD.</Empty>
  else if (step === 'dashboard') {
    const count = (status: string) => ads.filter((a) => a.versions[0]?.status === status).length
    body = (
      <>
        <dl className="card studio-brief">
          {[
            ['All ads', ads.length],
            ['Waiting for approval', count('draft') + count('pending_second')],
            ['Approved', count('approved')],
            ['Rejected', count('rejected')],
          ].map(([name, value]) => (
            <div key={name}>
              <dt className="small mut">{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <AdList ads={ads} ui={ui} onOpen={(id) => show(id, 'poster')} />
      </>
    )
  } else {
    const offered = LANGUAGES.filter((l) => version.content.languages.includes(l.value))
    const approved = ads.filter((a) => a.versions.some((v) => v.status === 'approved'))
    body = (
      <>
        <div className="card stack">
          <label className="field">
            Choose an ad
            <select className="input" value={ad.ad_id} onChange={(e) => setAdId(Number(e.target.value))}>
              {ads.map((a) => (
                <option key={a.ad_id} value={a.ad_id}>
                  #{a.ad_id} {a.product}
                </option>
              ))}
            </select>
          </label>
          {offered.length > 1 && (
            <Segmented label={ui.language!} options={offered} value={shown} onChange={setLanguage} />
          )}
        </div>
        {step === 'poster' && (
          <div className="card">
            <Poster
              key={version.version_id}
              versionId={version.version_id}
              language={shown}
              options={options}
            />
          </div>
        )}
        {step === 'text' &&
          offered.map((l) => (
            <div key={l.value} className="card studio-copy" lang={l.value.slice(0, 2)}>
              <span className="small mut">{l.label}</span>
              <b>{version.content.best[l.value].headline}</b>
              <p>{version.content.best[l.value].primary_text}</p>
              <span className="pill">{version.content.best[l.value].cta}</span>
            </div>
          ))}
        {step === 'approved' && (
          <>
            <div className="card">
              <Review
                key={`${version.version_id}-${shown}`}
                ad={ad}
                version={version}
                language={shown}
                options={options}
                onRejected={() => {}}
              />
            </div>
            <b>Approved ads</b>
            {approved.length > 0 ? (
              <AdList ads={approved} ui={ui} onOpen={(id) => show(id, 'poster')} />
            ) : (
              <Empty>No ad is approved yet.</Empty>
            )}
          </>
        )}
      </>
    )
  }

  return (
    <div className="stack studio-enter" key={step}>
      <h2 className="ad-panel-title">{info.name}</h2>
      {body}
    </div>
  )
}

const VERIFICATION = { verified: 'Verified', not_verified: 'Not verified' } as const

/** The social accounts the ads will go out from. Nothing secret is shown, only whether it is added. */
function Accounts({ note }: { note?: string }) {
  const accounts = useAccounts()
  if (accounts.isError) return <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} />
  if (!accounts.data) return <Loading />
  if (accounts.data.length === 0) return <Empty>No account is added yet.</Empty>
  return (
    <>
      {note && <p className="small mut">{note}</p>}
      {accounts.data.map((a) => (
        <section key={a.platform} className="card stack" aria-label={a.label}>
          <div className="pills">
            <b>{a.label}</b>
            <span className={`pill${a.connected ? '' : ' warn'}`}>
              {a.connected ? 'Connected' : 'Not connected'}
            </span>
            <span className={`pill${a.status === 'verified' ? '' : ' warn'}`}>{VERIFICATION[a.status]}</span>
          </div>
          <dl className="studio-brief">
            {(
              [
                ['Account name', a.name],
                ...Object.entries(a.details),
                ['Account ID', a.account_id],
                ['Owner email', a.owner_email],
                ['Credentials', a.credentials_set ? 'Added' : 'Not added yet'],
              ] as [string, string][]
            ).map(([name, value]) => (
              <div key={name}>
                <dt className="small mut">{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {a.note && <p className="small mut">{a.note}</p>}
        </section>
      ))}
    </>
  )
}

function AdList({
  ads,
  ui,
  onOpen,
}: {
  ads: Ad[]
  ui: Record<string, string>
  onOpen: (id: number) => void
}) {
  return (
    <div className="opts">
      {ads.map((a) => (
        <button key={a.ad_id} type="button" className="ghost adrow" onClick={() => onOpen(a.ad_id)}>
          <b>
            #{a.ad_id} {a.product}
          </b>
          <Status status={a.versions[0]?.status ?? 'draft'} ui={ui} />
        </button>
      ))}
    </div>
  )
}

/** A plain form that writes a new ad, with no chat. */
function Generate({ options, onMade }: { options: Options; onMade: (id: number) => void }) {
  const action = useStudioAction()
  const domains = options.domains.filter((d) => d.status === 'ready' && d.products.length > 0)
  // A festival ad also needs a season, which is asked for in the chat.
  const types = options.poster_types.filter((p) => p.id !== 'festival')
  const [domainId, setDomainId] = useState(domains[0]?.id ?? '')
  const domain = domains.find((d) => d.id === domainId)
  const [product, setProduct] = useState('')
  const [company, setCompany] = useState('')
  const [other, setOther] = useState('')
  const [posterType, setPosterType] = useState('product')
  const [languages, setLanguages] = useState<Language[]>(['english'])
  // The domain's own name is the whole-domain ad.
  const chosen =
    domain && (domain.products.includes(product) || product === domain.name)
      ? product
      : (domain?.products[0] ?? '')

  const make = (e: FormEvent) => {
    e.preventDefault()
    action.mutate(
      {
        path: '/ads',
        body: {
          domain: domainId,
          product: other.trim() || chosen,
          poster_type: posterType,
          languages,
          company_name: company,
        },
      },
      { onSuccess: (ad) => onMade(ad.ad_id) },
    )
  }

  return (
    <form className="card stack" aria-label="New ad" onSubmit={make}>
      <label className="field">
        Company name (shown on the poster)
        <input
          className="input"
          value={company}
          maxLength={40}
          onChange={(e) => setCompany(e.target.value)}
        />
      </label>
      <label className="field">
        Domain
        <select className="input" value={domainId} onChange={(e) => setDomainId(e.target.value)}>
          {domains.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        Product
        <select className="input" value={chosen} onChange={(e) => setProduct(e.target.value)}>
          {domain && <option value={domain.name}>Whole domain: {domain.name}</option>}
          {domain?.products.map((p) => (
            <option key={p}>{p}</option>
          ))}
        </select>
      </label>
      <label className="field">
        Or any other product
        <input className="input" value={other} maxLength={60} onChange={(e) => setOther(e.target.value)} />
      </label>
      <label className="field">
        Poster type
        <select className="input" value={posterType} onChange={(e) => setPosterType(e.target.value)}>
          {types.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="filters">
        <legend className="small">Languages</legend>
        {LANGUAGES.map((l) => (
          <label key={l.value}>
            <input
              type="checkbox"
              checked={languages.includes(l.value)}
              onChange={(e) =>
                setLanguages(
                  e.target.checked ? [...languages, l.value] : languages.filter((x) => x !== l.value),
                )
              }
            />{' '}
            {l.label}
          </label>
        ))}
      </fieldset>
      {action.error && (
        <div className="banner" role="alert">
          {action.error.message}
        </div>
      )}
      <button className="btn" disabled={action.isPending || !chosen || languages.length === 0}>
        {action.isPending ? 'Writing the ad…' : 'Generate AD'}
      </button>
    </form>
  )
}
