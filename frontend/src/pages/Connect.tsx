import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { useMockMode } from '../api/ads'
import {
  POSTER_SIZE,
  picture,
  redirect,
  useInstagramAds,
  useInstagramDisconnect,
  useInstagramLogin,
  useInstagramPost,
  useInstagramStatus,
  type InstagramAccount,
  type InstagramAd,
  type InstagramStatus,
  type PostStatus,
} from '../api/connect'
import { usePoster } from '../api/studio'
import { PageHead } from '../components/PageHead'
import { Empty, ErrorState, Loading } from '../components/States'
import '../studio.css'

const MAX_CAPTION = 2200
const POPUP = 'popup=yes,width=620,height=760'
const WAIT_MS = 10 * 60 * 1000 // how long a login may take, the same as the server allows

const STATUS: Record<PostStatus, string> = {
  waiting: 'Waiting',
  scheduled: 'Scheduled',
  dry_run: 'Dry run (logged, not posted)',
  posted: 'Posted',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

const svgUrl = (svg: string) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`

/** The address (scheme, host, port) of a web address, or null if it is not one. */
function originOf(address: string): string | null {
  try {
    return new URL(address).origin
  } catch {
    return null
  }
}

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

/** One approved ad: its poster, a caption the admin can edit, and a Post button that asks first. */
function AdPost({
  ad,
  status,
  account,
}: {
  ad: InstagramAd
  status: InstagramStatus
  account: InstagramAccount
}) {
  const [text, setText] = useState(ad.caption)
  const [drawError, setDrawError] = useState<string | null>(null)
  const poster = usePoster(ad.version_id, ad.language, POSTER_SIZE, false)
  const post = useInstagramPost()
  const closed = ad.status === 'dry_run' || ad.status === 'posted' || ad.status === 'scheduled'
  const edited = text.trim() !== ad.written.trim()
  const tooLong = text.length > MAX_CAPTION
  const needsPicture = !status.dry_run
  const failure = drawError ?? post.error?.message ?? (ad.status === 'failed' ? ad.error : null)

  async function send() {
    const how = status.dry_run
      ? 'This is a dry run: the post is only logged, nothing is published.'
      : 'This publishes the post to Instagram now.'
    if (!window.confirm(`Post "${ad.product}" to Instagram as @${account.username}?\n\n${how}`)) return
    setDrawError(null)
    let image: string | undefined
    if (needsPicture) {
      try {
        image = await picture.jpeg(poster.data?.svg ?? '')
      } catch (error) {
        setDrawError(error instanceof Error ? error.message : 'The poster could not be drawn')
        return
      }
    }
    post.mutate({ versionId: ad.version_id, caption: text, image })
  }

  return (
    <li className="card connect-ad" aria-label={`Ad ${ad.ad_id}`}>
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
          <span className={`pill${ad.status === 'failed' ? ' warn' : ''}`}>{STATUS[ad.status]}</span>
        </div>
        <label className="field">
          Caption
          <textarea
            className="input connect-caption"
            aria-label={`Caption for ad ${ad.ad_id}`}
            rows={9}
            value={text}
            disabled={closed || post.isPending}
            onChange={(e) => {
              setText(e.target.value)
              if (post.isError) post.reset() // the refusal was about the old wording
            }}
          />
        </label>
        <div className="pills">
          <span className={`small${tooLong ? '' : ' mut'}`}>
            {text.length} / {MAX_CAPTION}
          </span>
          {edited && !closed && (
            <button className="ghost" onClick={() => setText(ad.written)}>
              Use the written caption
            </button>
          )}
        </div>
        {failure && (
          <p className="banner" role="alert">
            {failure}
          </p>
        )}
        {ad.status === 'dry_run' && (
          <p className="small">Dry run: this post was logged. Nothing was posted to Instagram.</p>
        )}
        {ad.status === 'posted' && (
          <p>
            Posted.{' '}
            {ad.link ? (
              <a href={ad.link} target="_blank" rel="noopener noreferrer">
                View the post on Instagram
              </a>
            ) : (
              <span className="small mut">Instagram did not give a link.</span>
            )}
          </p>
        )}
        {!closed && (
          <div>
            <button
              className="btn"
              disabled={
                post.isPending ||
                !text.trim() ||
                tooLong ||
                (needsPicture && !poster.data) ||
                status.live_problems.length > 0
              }
              onClick={() => void send()}
            >
              {post.isPending ? 'Posting…' : ad.status === 'failed' ? 'Try again' : 'Post'}
            </button>
          </div>
        )}
      </div>
    </li>
  )
}

/** The admin logs in to Instagram here. Then each approved ad gets a caption and can be posted. */
export function Connect() {
  const mock = useMockMode()
  const [params, setParams] = useSearchParams()
  const [waiting, setWaiting] = useState(false) // the Meta login is open in a popup window
  const [loginError, setLoginError] = useState<string | null>(() => params.get('error'))
  const popup = useRef<Window | null>(null)
  const status = useInstagramStatus(!mock, waiting)
  const connected = status.data?.connected === true
  const ads = useInstagramAds(!mock && connected)
  const login = useInstagramLogin()
  const disconnect = useInstagramDisconnect()
  const { refetch } = status
  const origin = status.data ? originOf(status.data.redirect_uri) : null

  // The address carried the outcome of a login that took over the page. It is shown once, then removed.
  useEffect(() => {
    if (params.get('connected') || params.get('error')) setParams({}, { replace: true })
  }, [params, setParams])

  const stop = () => {
    setWaiting(false)
    try {
      popup.current?.close()
    } catch {
      // a window that is already gone cannot be closed again
    }
    popup.current = null
  }

  // Logged in: stop waiting and close the popup. The popup closes itself, too, when it can.
  useEffect(() => {
    if (waiting && connected) stop()
  }, [waiting, connected])

  // The popup reports how the login went. Only a message from the address Meta sends the admin back to counts.
  useEffect(() => {
    if (!waiting || !origin) return
    const onMessage = (event: MessageEvent) => {
      const message = event.data as { type?: string; ok?: boolean; message?: string } | null
      if (event.origin !== origin || message?.type !== 'cargoflow:instagram-login') return
      if (message.ok) void refetch()
      else {
        stop()
        setLoginError(message.message ?? 'The Instagram login failed')
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [waiting, origin, refetch])

  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(stop, WAIT_MS)
    return () => clearTimeout(timer)
  }, [waiting])

  function logIn() {
    setLoginError(null)
    // The window opens now, while the click still counts for the browser, and is pointed at Meta once we have the address.
    const win = window.open('about:blank', 'instagram-login', POPUP)
    login.mutate(win !== null, {
      onSuccess: ({ url }) => {
        if (win === null) return redirect.to(url) // popups are blocked: the login takes over the page instead
        popup.current = win
        win.location.href = url
        setWaiting(true)
      },
      onError: (error) => {
        win?.close()
        setLoginError(error.message)
      },
    })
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
  const failure = loginError ?? disconnect.error?.message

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
                  <div className="small mut">Facebook Page: {account.page_name}</div>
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
                Log in with the Facebook account that manages the Page <b>{s.linked_page}</b>, which is linked
                to the Instagram account <b>@{s.username}</b>. The login opens in a new window.
              </p>
              <div className="pills">
                <button
                  className="btn"
                  disabled={!s.configured || login.isPending || waiting}
                  onClick={logIn}
                >
                  {waiting ? 'Waiting for the login…' : 'Log in to Instagram'}
                </button>
                {waiting && (
                  <button className="ghost" onClick={stop}>
                    Cancel
                  </button>
                )}
              </div>
              {!s.configured && (
                <p className="small mut">
                  To log in, add {s.missing.join(' and ')} to infra/.env and restart the ad agent. In your
                  Meta app, set the redirect address to <code>{s.redirect_uri}</code>.
                </p>
              )}
            </>
          )}
          {s.dry_run ? (
            <p className="small mut">
              Dry run: a post is only logged, nothing is published. To publish for real, set
              INSTAGRAM_DRY_RUN=false in infra/.env.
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
                <AdPost key={ad.version_id} ad={ad} status={s} account={account} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </>
  )
}
