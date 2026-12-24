import { useState, type ReactNode } from 'react'
import {
  EXPIRED,
  picture,
  useInstagramDetails,
  useInstagramPost,
  type InstagramDetails,
  type PostStatus,
} from '../../api/connect'
import type { Language } from '../../api/studio'
import '../../studio.css'
import { ErrorState, Loading } from '../States'
import { useInstagramPopup } from './useInstagramPopup'

const STATUS: Record<PostStatus, string> = {
  waiting: 'Not posted yet',
  scheduled: 'Scheduled',
  posting: 'Posting',
  dry_run: 'Dry run (logged, not posted)',
  posted: 'Posted',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

/** A post that has been sent, or is being sent, cannot be sent again. A dry run can, once posting is for real. */
const SENT: PostStatus[] = ['scheduled', 'posting', 'posted']

function Editor({
  details,
  svg,
  preview,
  connect,
}: {
  details: InstagramDetails
  svg?: string
  preview?: ReactNode
  connect: boolean
}) {
  // The login runs in a popup window: the admin types their own details into Meta's page, never into this app.
  const instagram = useInstagramPopup({ enabled: connect })
  const setup = instagram.status.data
  const [text, setText] = useState(details.caption)
  const [drawError, setDrawError] = useState<string | null>(null)
  const post = useInstagramPost()
  // Straight after a post, what the server answered is shown, until the details have been asked for again.
  const d = post.data?.version_id === details.version_id ? post.data : details
  const sent = SENT.includes(d.status) || (d.status === 'dry_run' && d.dry_run)
  const shown = sent ? d.caption : text
  const total = shown.trim().length + d.suffix.length // the caption, then the link and the hashtags
  const tooLong = total > d.limit
  const edited = text.trim() !== d.written.trim()
  const failure = drawError ?? post.error?.message ?? (d.status === 'failed' ? d.error : null)

  async function send() {
    const how = d.dry_run
      ? 'This is a dry run: the post is only logged, nothing is published.'
      : 'This publishes the post to Instagram now.'
    if (!window.confirm(`Post "${d.product}" to Instagram as ${d.account}?\n\n${how}`)) return
    setDrawError(null)
    let image: string | undefined
    if (!d.dry_run) {
      try {
        image = await picture.jpeg(svg ?? (await picture.svg(d.version_id, d.language)))
      } catch (error) {
        setDrawError(error instanceof Error ? error.message : 'The poster could not be drawn')
        return
      }
    }
    post.mutate({ versionId: d.version_id, language: d.language, caption: text, image })
  }

  return (
    <section className="card stack" aria-label="Instagram post">
      <div className="pills">
        <b>Instagram post</b>
        <span className={`pill${d.status === 'failed' ? ' warn' : ''}`}>{STATUS[d.status]}</span>
        <span className="small mut">
          {d.language} · {d.account ? `as ${d.account}` : 'not connected'}
        </span>
      </div>
      {preview}
      <label className="field">
        Caption
        <textarea
          className="input connect-caption"
          aria-label="Caption"
          rows={9}
          value={shown}
          disabled={sent || post.isPending}
          onChange={(e) => {
            setText(e.target.value)
            if (post.isError) post.reset() // the refusal was about the old wording
          }}
        />
      </label>
      <div className="pills">
        <span className={`small${tooLong ? '' : ' mut'}`} aria-label="Characters used">
          {total} / {d.limit}
        </span>
        {edited && !sent && (
          <button className="ghost" onClick={() => setText(d.written)}>
            Use the written caption
          </button>
        )}
      </div>
      <dl className="ig-details" aria-label="Post details">
        <div>
          <dt className="small mut">Hashtags</dt>
          <dd>
            {d.hashtags.length > 0 ? (
              <span className="pills">
                {d.hashtags.map((tag) => (
                  <span key={tag} className="pill">
                    {tag}
                  </span>
                ))}
              </span>
            ) : (
              <span className="mut">None</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="small mut">Link</dt>
          <dd>{d.link ?? <span className="mut">None (the approved ad has no link)</span>}</dd>
        </div>
        <div>
          <dt className="small mut">Location</dt>
          <dd>
            {d.location ? (
              d.location.name
            ) : (
              <span className="mut">
                {d.connected
                  ? 'None (the Page has no location, so the post has none)'
                  : 'Known once Instagram is connected'}
              </span>
            )}
          </dd>
        </div>
        <div>
          <dt className="small mut">Alt text</dt>
          <dd>{d.alt_text}</dd>
        </div>
      </dl>
      {failure && (
        <p className="banner" role="alert">
          {failure}
        </p>
      )}
      {d.status === 'dry_run' && (
        <p className="small">
          Dry run: this post was logged. Nothing was posted to Instagram. Post ID: {d.post_id}
        </p>
      )}
      {d.status === 'posted' && (
        <p>
          Posted. Post ID: {d.post_id}.{' '}
          {d.post_link ? (
            <a href={d.post_link} target="_blank" rel="noopener noreferrer">
              View the post on Instagram
            </a>
          ) : (
            <span className="small mut">Instagram did not give a link.</span>
          )}
        </p>
      )}
      {!d.connected && !sent && (
        <p className="small" role="status">
          Instagram is not connected. Log in first with the Connect Instagram button below.
        </p>
      )}
      {failure === EXPIRED && <p className="small">Log in to Instagram again, then press Try again.</p>}
      {d.live_problems.length > 0 && !sent && (
        <p className="small" role="alert">
          Real posting is on, but it cannot work yet: {d.live_problems.join('; ')}.
        </p>
      )}
      {connect && (
        <div className="pills">
          {d.connected && <span className="small">Connected: {d.account}</span>}
          <button
            type="button"
            className="ghost"
            onClick={instagram.logIn}
            disabled={!setup?.configured || instagram.starting || instagram.waiting}
          >
            {instagram.waiting
              ? 'Waiting for the login…'
              : d.connected
                ? 'Connect again'
                : 'Connect Instagram'}
          </button>
          {instagram.waiting && (
            <button type="button" className="ghost" onClick={instagram.cancel}>
              Cancel
            </button>
          )}
          {setup && !setup.configured && (
            <small className="mut">Add {setup.missing.join(' and ')} to infra/.env first.</small>
          )}
        </div>
      )}
      {instagram.error && (
        <p className="banner" role="alert">
          {instagram.error}
        </p>
      )}
      {!sent && (
        <div>
          <button
            className="btn"
            disabled={post.isPending || !d.connected || !text.trim() || tooLong || d.live_problems.length > 0}
            onClick={() => void send()}
          >
            {post.isPending ? 'Posting…' : d.status === 'failed' ? 'Try again' : 'Post'}
          </button>
        </div>
      )}
    </section>
  )
}

/**
 * What an approved version will be posted to Instagram with, in one language: the caption (which can be edited),
 * the hashtags, the link, the location and the alt text. A Post button asks first, and a version is posted once.
 * `svg` is the poster, if the page already has it. Only a real post needs it, and then it is asked for when missing.
 */
export function InstagramPost({
  versionId,
  language,
  svg,
  preview,
  connect = false,
}: {
  versionId: number
  language: Language
  svg?: string
  preview?: ReactNode
  /** Shows the Connect Instagram button, which logs in in a popup window. */
  connect?: boolean
}) {
  const details = useInstagramDetails(versionId, language)
  if (details.isError) return <ErrorState error={details.error} onRetry={() => void details.refetch()} />
  if (!details.data) return <Loading />
  // A new version, or another language, starts from its own wording.
  return (
    <Editor
      key={`${details.data.version_id}-${details.data.language}`}
      details={details.data}
      svg={svg}
      preview={preview}
      connect={connect}
    />
  )
}
