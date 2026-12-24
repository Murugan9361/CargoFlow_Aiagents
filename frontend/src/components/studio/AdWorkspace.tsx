import { useState } from 'react'
import { useMockMode } from '../../api/ads'
import { useAds, useOptions, type Language } from '../../api/studio'
import '../../studio.css'
import { Segmented } from '../Segmented'
import { Empty, ErrorState, Loading } from '../States'
import { AdPanel } from './AdPanels'
import { AdSteps, type StepId } from './AdSteps'
import { LiveSteps, usePosterSteps, type StepStatus } from './LiveSteps'
import { InstagramPost } from './InstagramPost'
import { Poster } from './Poster'
import { Publish } from './Publish'
import { Review, Status } from './Review'
import { AdChat } from './AdChat'

const LANGUAGES = [
  { value: 'english', label: 'English' },
  { value: 'tamil', label: 'தமிழ்' },
  { value: 'hindi', label: 'हिन्दी' },
] as const

/** The Ad Agent page: the ad being made on the left, the chat that asks for and approves it on the right. */
export function AdWorkspace() {
  const [language, setLanguage] = useState<Language>('english')
  const [adId, setAdId] = useState<number | null>(null)
  /** null follows the newest version, so an edit shows up by itself. */
  const [versionId, setVersionId] = useState<number | null>(null)
  const [note, setNote] = useState<string | null>(null)
  /** The request being worked on; null when the page is only showing a saved ad. */
  const [run, setRun] = useState<{ text: StepStatus; versionId: number | null } | null>(null)
  /** What the chat has understood so far, and whether it is still asking for the rest. */
  const [brief, setBrief] = useState<{ slots: Record<string, unknown>; asking: boolean } | null>(null)
  /** The languages picked in the chat for the request being worked on. */
  const [wanted, setWanted] = useState<Language[] | null>(null)
  /** The menu button that is open; null shows the ad being made. */
  const [step, setStep] = useState<StepId | null>(null)
  const demo = useMockMode()
  const ads = useAds()
  const picked = ads.data?.find((a) => a.ad_id === adId)
  const shownVersion = picked?.versions.find((v) => v.version_id === versionId) ?? picked?.versions[0]
  const chosen = (run?.text !== 'working' && shownVersion?.content.languages) ||
    wanted || ['english', 'tamil', 'hindi']
  const posters = usePosterSteps(run?.versionId ?? null, chosen)
  const options = useOptions('english')

  const failed = options.isError ? options : ads.isError ? ads : null
  if (failed) return <ErrorState error={failed.error} onRetry={() => void failed.refetch()} />
  if (!options.data || !ads.data) return <Loading />

  const ui = options.data.ui
  // Nothing is shown until a request is made or an earlier ad is picked.
  const ad = ads.data.find((a) => a.ad_id === adId)
  const version = ad?.versions.find((v) => v.version_id === versionId) ?? ad?.versions[0]
  const domainName = options.data.domains.find((d) => d.id === ad?.domain)?.name
  const open = (id: number) => {
    setAdId(id)
    setVersionId(null)
    setNote(null)
    setRun(null)
    setBrief(null)
  }
  const current = chosen.includes(language) ? language : chosen[0]!
  const offered = LANGUAGES.filter((l) => chosen.includes(l.value))
  const asking = brief?.asking === true
  const known = brief && [
    { name: 'Domain', value: options.data.domains.find((d) => d.id === brief.slots.domain)?.name },
    { name: 'Product', value: brief.slots.product as string | undefined },
    {
      name: 'Poster type',
      value: options.data.poster_types.find((p) => p.id === brief.slots.poster_type)?.name,
    },
    { name: 'Language', value: wanted && offered.map((l) => l.label).join(', ') },
  ]
  const picker = (
    <label className="field">
      {ui.saved_ads}
      <select className="input" value={ad?.ad_id ?? ''} onChange={(e) => open(Number(e.target.value))}>
        {!ad && <option value="">Open an earlier ad</option>}
        {ads.data.map((a) => (
          <option key={a.ad_id} value={a.ad_id}>
            #{a.ad_id} {a.product}
          </option>
        ))}
      </select>
    </label>
  )

  // Steps belong to one version: after an edit or another choice they no longer apply.
  const live = run && (run.text !== 'done' || run.versionId === version?.version_id) ? run : null
  const writing = live?.text === 'working'
  const made = live?.text === 'done'
  const ready = made && posters.every((p) => p.status === 'done')
  const broken = live?.text === 'failed' || (made && posters.some((p) => p.status === 'failed'))
  const steps = live && [
    { name: `Text: ${offered.map((l) => l.label).join(', ')}`, status: live.text },
    ...(made ? posters : posters.map((p) => ({ name: p.name, status: 'waiting' as const }))),
    { name: 'Ready for your approval', status: ready ? ('done' as const) : ('waiting' as const) },
  ]
  // While a request is being built, each result appears only once its own step has finished.
  const shown = offered.filter((_, i) => !made || posters[i]?.finished)
  const readyNote =
    ready && version?.status === 'draft'
      ? `Your ad is ready on the left. ${
          version.reviews_needed.length > version.reviewed.length
            ? `Mark ${version.reviews_needed.map((l) => LANGUAGES.find((x) => x.value === l)!.label).join(' and ')} as reviewed, then`
            : 'Please'
        } Approve, Edit or Reject.${version.source === 'mock' ? ` [${ui.mock_label}]` : ''}`
      : null

  return (
    <>
      <section className="ad-work" aria-label="Working area">
        <AdSteps active={step} onPick={setStep} />
        {step ? (
          <AdPanel step={step} ads={ads.data} options={options.data} onStep={setStep} />
        ) : (
          <div className="stack">
            {known && (
              <dl className="card studio-brief studio-enter" aria-label="Request details">
                {known.map((k) => (
                  <div key={k.name}>
                    <dt className="small mut">{k.name}</dt>
                    <dd>{k.value ?? <span className="mut">Waiting for your answer</span>}</dd>
                  </div>
                ))}
              </dl>
            )}
            {steps && <LiveSteps steps={steps} />}
            {writing || asking ? null : ad && version ? (
              <>
                <div className="card stack">
                  <div className="filters">
                    {picker}
                    <span className="pill">{domainName ?? ad.domain}</span>
                    <Status status={version.status} ui={ui} />
                  </div>
                </div>
                {shown.length > 0 && (
                  <div className="card studio-enter" key={`poster-${version.version_id}`}>
                    <Poster versionId={version.version_id} language={current} options={options.data} tucked />
                  </div>
                )}
                {shown.map((l, i) => {
                  const copy = version.content.best[l.value]
                  return (
                    <div
                      key={`${version.version_id}-${l.value}`}
                      className="card studio-copy studio-enter"
                      style={{ animationDelay: `${i * 400}ms` }}
                      lang={l.value.slice(0, 2)}
                    >
                      <span className="small mut">{l.label}</span>
                      <b>{copy.headline}</b>
                      <p>{copy.primary_text}</p>
                      <span className="pill">{copy.cta}</span>
                    </div>
                  )
                })}
                {!demo && version.status === 'approved' && version === ad.versions[0] && (
                  <InstagramPost key={`${version.version_id}-${current}`} versionId={version.version_id} language={current} connect />
                )}
              </>
            ) : (
              !live &&
              !brief && (
                <>
                  <Empty>Tell the chatbot what you want. Your ad will be built here.</Empty>
                  {ads.data.length > 0 && <div className="card">{picker}</div>}
                </>
              )
            )}
          </div>
        )}
      </section>
      <AdChat
        adId={ad?.ad_id ?? null}
        mockLabel={ui.mock_label ?? 'template text (mock mode)'}
        note={note ?? (broken ? 'Something failed. See the steps on the left.' : readyNote)}
        onReset={() => {
          setAdId(null)
          setVersionId(null)
          setNote(null)
          setRun(null)
          setBrief(null)
          setWanted(null)
        }}
        onSend={(languages) => {
          setStep(null)
          setNote(null)
          setWanted(languages ?? null)
          // A finished request's details do not belong to the next one.
          if (!asking) setBrief(null)
          setRun({ text: 'working', versionId: null })
        }}
        onFail={() => setRun({ text: 'failed', versionId: null })}
        onAnswer={(answer) => {
          if (answer.ad_id && !answer.question) open(answer.ad_id)
          const newest = answer.ad?.versions[0]
          setBrief({ slots: answer.slots, asking: !!answer.question })
          if (newest) {
            setLanguage(newest.content.languages[0]!)
            setRun({ text: 'done', versionId: newest.version_id })
          } else setRun(answer.question ? null : { text: 'failed', versionId: null })
        }}
        approval={
          ad && version && !asking && (!live || ready) ? (
            <section className="studio-approval" aria-label="Approval">
              <b>
                #{ad.ad_id} {ad.product} · v{version.number}
              </b>
              {offered.length > 1 && (
                <Segmented label={ui.language!} options={offered} value={current} onChange={setLanguage} />
              )}
              <Review
                key={`${version.version_id}-${current}`}
                ad={ad}
                version={version}
                language={current}
                options={options.data}
                onRejected={setNote}
              />
              <Publish
                key={version.version_id}
                version={version}
                current={version === ad.versions[0]}
                options={options.data}
              />
              {ad.versions.length > 1 && (
                <div className="opts">
                  {ad.versions.map((v) => (
                    <button
                      key={v.version_id}
                      type="button"
                      className={`ghost adrow${v === version ? ' on' : ''}`}
                      aria-pressed={v === version}
                      onClick={() => setVersionId(v === ad.versions[0] ? null : v.version_id)}
                    >
                      <b>v{v.number}</b>
                      <Status status={v.status} ui={ui} />
                    </button>
                  ))}
                </div>
              )}
            </section>
          ) : null
        }
      />
    </>
  )
}
