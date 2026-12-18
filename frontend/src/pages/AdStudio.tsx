import { useState } from 'react'
import { Link } from 'react-router'
import { useAds, useOptions, type Language } from '../api/studio'
import { PageHead } from '../components/PageHead'
import { Segmented } from '../components/Segmented'
import { Empty, ErrorState, Loading } from '../components/States'
import { Poster } from '../components/studio/Poster'
import { Publish } from '../components/studio/Publish'
import { Review, Status } from '../components/studio/Review'
import { StudioChat } from '../components/studio/StudioChat'
import '../studio.css'

const LANGUAGES = [
  { value: 'english', label: 'English' },
  { value: 'tamil', label: 'தமிழ்' },
  { value: 'hindi', label: 'हिन्दी' },
] as const

export function AdStudio() {
  const [uiLanguage, setUiLanguage] = useState<Language>('english')
  const [language, setLanguage] = useState<Language>('english')
  const [adId, setAdId] = useState<number | null>(null)
  const [versionId, setVersionId] = useState<number | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const options = useOptions(uiLanguage)
  const ads = useAds()

  const failed = options.isError ? options : ads.isError ? ads : null
  if (failed) return <ErrorState error={failed.error} onRetry={() => void failed.refetch()} />
  if (!options.data || !ads.data) return <Loading />

  const ui = options.data.ui
  const ad = ads.data.find((a) => a.ad_id === adId) ?? ads.data[0]
  const version = ad?.versions.find((v) => v.version_id === versionId) ?? ad?.versions[0]
  const open = (id: number) => {
    setAdId(id)
    setVersionId(null)
  }

  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead title={ui.title!} subtitle={ui.subtitle!} />
      <p className="small">
        <Link to="/agents/ad/classic">{ui.classic}</Link>
      </p>
      <div className="studio">
        <div className="stack">
          {ad && version ? (
            <>
              <section className="card stack">
                <label className="field">
                  {ui.saved_ads}
                  <select className="input" value={ad.ad_id} onChange={(e) => open(Number(e.target.value))}>
                    {ads.data.map((a) => (
                      <option key={a.ad_id} value={a.ad_id}>
                        #{a.ad_id} {a.product}
                      </option>
                    ))}
                  </select>
                </label>
                <Segmented label={ui.language!} options={LANGUAGES} value={language} onChange={setLanguage} />
                <Review
                  key={`${version.version_id}-${language}`}
                  ad={ad}
                  version={version}
                  language={language}
                  options={options.data}
                  onRejected={setNote}
                />
              </section>
              <section className="card">
                <Poster versionId={version.version_id} language={language} options={options.data} />
              </section>
              <section className="card stack">
                <Publish
                  key={version.version_id}
                  version={version}
                  current={version === ad.versions[0]}
                  options={options.data}
                />
                <b>{ui.versions}</b>
                <div className="opts">
                  {ad.versions.map((v) => (
                    <button
                      key={v.version_id}
                      type="button"
                      className={`ghost adrow${v === version ? ' on' : ''}`}
                      aria-pressed={v === version}
                      onClick={() => setVersionId(v.version_id)}
                    >
                      <b>v{v.number}</b>
                      <Status status={v.status} ui={ui} />
                    </button>
                  ))}
                </div>
              </section>
            </>
          ) : (
            <Empty>{ui.no_ads}</Empty>
          )}
        </div>
        <StudioChat
          options={options.data}
          adId={ad?.ad_id ?? null}
          note={note}
          onOpen={open}
          onAnswer={(answer) => {
            setUiLanguage(answer.language)
            setLanguage(answer.language)
            setNote(null)
            if (answer.ad_id && !answer.question) open(answer.ad_id)
          }}
        />
      </div>
    </>
  )
}
