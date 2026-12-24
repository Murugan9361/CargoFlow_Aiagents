import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { useMockMode } from '../api/ads'
import {
  POSTER_SIZE,
  useInstagramAds,
  useInstagramDisconnect,
  type InstagramAccount,
  type InstagramAd,
} from '../api/connect'
import { usePoster, type Language } from '../api/studio'
import { PageHead } from '../components/PageHead'
import { InstagramPost } from '../components/studio/InstagramPost'
import { useInstagramPopup } from '../components/studio/useInstagramPopup'
import { Empty, ErrorState, Loading } from '../components/States'
import '../studio.css'

const svgUrl = (svg: string) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`

function Avatar({ account }: { account: InstagramAccount }) {
  const [broken, setBroken] = useState(false)
  if (account.avatar_url && !broken)
    return (
      <img
        className="connect-avatar"
        src={account.avatar_url}
        alt={`${account.name} profile picture`}
        referrerPolicy="no-referrer"
        onError={() => setBroken(true)}
      />
    )
  return (
    <span className="connect-avatar" aria-hidden="true">
      {account.name.charAt(0).toUpperCase()}
    </span>
  )
}

/** One approved ad: its poster and the Instagram post card, in the language the admin picks. */
function AdPost({ ad }: { ad: InstagramAd }) {
  const [language, setLanguage] = useState<Language>(ad.languages[0]!)
  const poster = usePoster(ad.version_id, language, POSTER_SIZE, false)
  return (
    <li className="connect-ad" aria-label={`Ad ${ad.ad_id}`}>
      <div className="connect-poster">
        {poster.data ? (
          <img className="studio-poster" src={svgUrl(poster.data.svg)} alt={`Poster for ${ad.product}`} />
        ) : poster.isError ? (
          <p className="small mut">The poster could not be loaded.</p>
        ) : (
          <Loading />
        )}
      </div>
      <div className="stack">
        <div className="pills">
          <b>
            #{ad.ad_id} {ad.product}
          </b>
          {ad.languages.length > 1 && (
            <select
              className="input"
              aria-label={`Language for ad ${ad.ad_id}`}
              value={language}
              onChange={(e) => setLanguage(e.target.value as Language)}
            >
              {ad.languages.map((l) => (
                <option key={l} value={l}>
                  {l}
                </option>
              ))}
            </select>
          )}
        </div>
        <InstagramPost key={language} versionId={ad.version_id} language={language} svg={poster.data?.svg} />
      </div>
    </li>
  )
}

/** The admin logs in to Instagram here. Then each approved ad gets a caption and can be posted. */
export function Connect() {
  const mock = useMockMode()
  const [params, setParams] = useSearchParams()
  const [urlError, setUrlError] = useState<string | null>(() => params.get('error'))
  const login = useInstagramPopup({ enabled: !mock })
  const status = login.status
  const connected = status.data?.connected === true
  const ads = useInstagramAds(!mock && connected)
  const disconnect = useInstagramDisconnect()
  const { waiting } = login

  // The address carried the outcome of a login that took over the page. It is shown once, then removed.
  useEffect(() => {
    if (params.get('connected') || params.get('error')) setParams({}, { replace: true })
  }, [params, setParams])

  function logIn() {
    setUrlError(null)
    login.logIn()
  }

  const head = (
    <PageHead
      title="Connect"
      subtitle="Log in to Instagram, then review the caption of an approved ad and post it."
    />
  )
  if (mock)
    return (
      <>
        {head}
        <div className="banner">
          This is the demo login, so nothing can be connected. Sign in with the admin account to log in to
          Instagram.
        </div>
      </>
    )
  if (status.isError) return <ErrorState error={status.error} onRetry={() => void status.refetch()} />
  if (!status.data) return <Loading />

  const s = status.data
  const account = s.account
  const failure = login.error ?? urlError ?? disconnect.error?.message

  return (
    <>
      {head}
      {failure && (
        <div className="banner" role="alert">
          {failure}
        </div>
      )}
      <div className="connect-grid">
        <section className="card stack" aria-label="Instagram account">
          <div className="pills">
            <b>Instagram</b>
            <span className={`pill${connected ? '' : ' warn'}`}>
              {connected ? 'Connected' : 'Not connected'}
            </span>
          </div>
          {connected && account ? (
            <>
              <div className="connect-account">
                <Avatar account={account} />
                <div>
                  <b>{account.name}</b>
                  <div className="small mut">@{account.username}</div>
                  {account.page_name && <div className="small mut">Facebook Page: {account.page_name}</div>}
                </div>
              </div>
              <div>
                <button className="ghost" disabled={disconnect.isPending} onClick={() => disconnect.mutate()}>
                  Disconnect
                </button>
              </div>
            </>
          ) : (
            <>
              <p>
                Log in to Instagram with a Business or Creator account. The login opens instagram.com in a new
                window, and this app never sees your password.
              </p>
              <div className="pills">
                <button className="btn" disabled={!s.configured || login.starting || waiting} onClick={logIn}>
                  {waiting ? 'Waiting for the login…' : 'Log in to Instagram'}
                </button>
                {waiting && (
                  <button className="ghost" onClick={login.cancel}>
                    Cancel
                  </button>
                )}
              </div>
              {!s.configured && (
                <p className="small mut">
                  To log in, add {s.missing.join(' and ')} to infra/.env and restart the ad agent. In the
                  Instagram settings of your Meta app, set the redirect address to{' '}
                  <code>{s.redirect_uri}</code>.
                </p>
              )}
            </>
          )}
          {s.dry_run ? (
            <p className="small mut">
              Dry run: a post is only logged, nothing is published. To publish for real, set POST_MODE=live in
              infra/.env.
            </p>
          ) : s.live_problems.length > 0 ? (
            <p className="small" role="alert">
              Real posting is on, but it cannot work yet: {s.live_problems.join('; ')}.
            </p>
          ) : (
            <p className="small">Real posting is on: a confirmed post is published to Instagram.</p>
          )}
        </section>

        <section className="stack" aria-label="Approved ads">
          {!connected || !account ? (
            <Empty>Log in to Instagram to see the approved ads and post them.</Empty>
          ) : ads.isError ? (
            <ErrorState error={ads.error} onRetry={() => void ads.refetch()} />
          ) : !ads.data ? (
            <Loading />
          ) : ads.data.length === 0 ? (
            <Empty>No ad is approved yet. Approve one in the Ad Agent and it will appear here.</Empty>
          ) : (
            <ul className="stack connect-list">
              {ads.data.map((ad) => (
                <AdPost key={ad.version_id} ad={ad} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </>
  )
}
