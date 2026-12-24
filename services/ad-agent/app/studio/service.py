"""Ads, versions, approvals and posting. Every query is filtered by company."""
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AdDraft
from app.social import adapters, caption, instagram_login, instagram_publish
from app.studio import data, safety
from app.studio import models as m

log = logging.getLogger(__name__)


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def get_ad(s: Session, company: str, ad_id: int) -> m.StudioAd:
    ad = s.get(m.StudioAd, ad_id)
    if ad is None or ad.company_id != company:
        raise HTTPException(404, "Unknown ad")
    return ad


def get_version(s: Session, company: str, version_id: int) -> tuple[m.StudioVersion, m.StudioAd]:
    version = s.get(m.StudioVersion, version_id)
    if version is None or version.company_id != company:
        raise HTTPException(404, "Unknown version")
    return version, get_ad(s, company, version.ad_id)


def _signoffs(s: Session, version_id: int) -> list[m.StudioSignoff]:
    return list(s.scalars(select(m.StudioSignoff).where(m.StudioSignoff.version_id == version_id)))


def approvers_needed(domain: str) -> int:
    return 2 if data.domains()[domain]["risk"] == "regulated" else 1


def required_reviews(content: dict[str, Any]) -> list[str]:
    return [language for language in content["languages"] if language != "english"]


_POST_FIELDS = ("platform", "status", "attempts", "scheduled_at", "posted_at", "link", "error", "payload")


def view(s: Session, ad: m.StudioAd) -> dict[str, Any]:
    versions = s.scalars(select(m.StudioVersion).where(m.StudioVersion.ad_id == ad.id).order_by(m.StudioVersion.number.desc()))
    out = []
    for v in versions:
        signed = _signoffs(s, v.id)
        posts = s.scalars(select(m.StudioPost).where(m.StudioPost.version_id == v.id).order_by(m.StudioPost.id))
        out.append({
            "version_id": v.id, "number": v.number, "status": v.status, "source": v.source, "content": v.content,
            "approved_by": v.approved_by, "approved_at": v.approved_at, "reject_reason": v.reject_reason,
            "created_at": v.created_at, "created_by": v.created_by,
            "approvals": [o.user for o in signed if o.kind == "approve"],
            "approvals_needed": approvers_needed(ad.domain),
            "reviewed": sorted({o.kind.split(":")[1] for o in signed if o.kind.startswith("review:")}),
            "reviews_needed": required_reviews(v.content),
            "posts": [{k: getattr(p, k) for k in _POST_FIELDS} for p in posts],
        })
    return {
        "ad_id": ad.id, "domain": ad.domain, "product": ad.product, "poster_type": ad.poster_type, "season": ad.season,
        "channel": ad.channel, "tone": ad.tone, "current_version": ad.current_version,
        "regulated": data.domains()[ad.domain]["risk"] == "regulated", "versions": out,
    }


def add_version(s: Session, ad: m.StudioAd, content: dict[str, Any], source: str, user: str) -> None:
    """A new version replaces the previous one, so an older approval can no longer be used."""
    if ad.id is not None:  # an edit needs approving again; first opening changes nothing
        _sync_draft(s, ad.company_id, content, "draft")
    number = 1
    if ad.id is None:
        ad.current_version = number
        s.add(ad)
        s.flush()
    else:
        for old in s.scalars(select(m.StudioVersion).where(m.StudioVersion.ad_id == ad.id)):
            number = max(number, old.number + 1)
            old.status = "superseded"
        ad.current_version = number
    version = m.StudioVersion(company_id=ad.company_id, ad_id=ad.id, number=number, status="draft",
                              source=source, content=content, created_by=user)
    s.add(version)
    s.commit()


def _sync_draft(s: Session, company: str, content: dict[str, Any], status: str) -> None:
    """Keeps the status in the page's saved-ads list the same as the version's."""
    draft = s.get(AdDraft, content["draft_id"]) if "draft_id" in content else None
    if draft is not None and draft.company_id == company:
        draft.status = status


def ad_for_draft(s: Session, company: str, draft_id: int) -> int | None:
    query = select(m.StudioVersion).where(m.StudioVersion.company_id == company).order_by(m.StudioVersion.id.desc())
    return next((v.ad_id for v in s.scalars(query) if v.content.get("draft_id") == draft_id), None)


def check_copy(b: dict[str, Any], copies: dict[str, dict[str, str]]) -> list[str]:
    problems = []
    for language, copy in copies.items():
        bad = safety.violations(" ".join(copy.values()), b["approved_facts"], b["product"]) + safety.length_problems(copy)
        problems += [f"{language}: {p}" for p in bad]
    return problems


def _open(version: m.StudioVersion, ad: m.StudioAd) -> None:
    if version.number != ad.current_version or version.status not in ("draft", "pending_second"):
        raise HTTPException(409, f"This version is {version.status}: it cannot be changed")


def review(s: Session, company: str, version_id: int, language: str, user: str) -> m.StudioAd:
    version, ad = get_version(s, company, version_id)
    _open(version, ad)
    if language not in required_reviews(version.content):
        raise HTTPException(422, "This language needs no review")
    if not any(o.kind == f"review:{language}" and o.user == user for o in _signoffs(s, version_id)):
        s.add(m.StudioSignoff(company_id=company, version_id=version_id, kind=f"review:{language}", user=user))
        s.commit()
    return ad


def approve(s: Session, company: str, version_id: int, user: str) -> m.StudioAd:
    version, ad = get_version(s, company, version_id)
    _open(version, ad)
    signed = _signoffs(s, version_id)
    reviewed = {o.kind.split(":")[1] for o in signed if o.kind.startswith("review:")}
    if missing := [x for x in required_reviews(version.content) if x not in reviewed]:
        raise HTTPException(409, f"Needs native review first: {', '.join(missing)}")
    approvers = [o.user for o in signed if o.kind == "approve"]
    if user in approvers:
        raise HTTPException(409, "You already approved this. A second approver is needed")
    s.add(m.StudioSignoff(company_id=company, version_id=version_id, kind="approve", user=user))
    approvers.append(user)
    if len(approvers) >= approvers_needed(ad.domain):
        version.status, version.approved_by, version.approved_at = "approved", ", ".join(approvers), now()
        _sync_draft(s, company, version.content, "approved")
    else:
        version.status = "pending_second"
    s.commit()
    return ad


def reject(s: Session, company: str, version_id: int, reason: str) -> m.StudioAd:
    version, ad = get_version(s, company, version_id)
    _open(version, ad)
    version.status, version.reject_reason = "rejected", reason
    _sync_draft(s, company, version.content, "rejected")
    s.commit()
    return ad


def _send(s: Session, post: m.StudioPost, version: m.StudioVersion, ad: m.StudioAd, text: str | None = None,
          image: bytes | None = None, language: str | None = None) -> None:
    """Posts one row, retrying as configured. The outcome is stored on the row.

    `language` picks the wording (the ad's first language by default). `text` replaces it: for Instagram that is the
    caption, and the link and the hashtags still follow it. `image` is the picture as a JPEG, which only a real post needs.
    """
    if version.status != "approved" or version.number != ad.current_version:
        post.status, post.error = "cancelled", "This version is no longer the approved one"
        return
    adapter = adapters.get_adapter(post.platform)
    language = language or version.content["languages"][0]
    copy = version.content["best"][language]
    extra: dict[str, Any] = {}
    if post.platform.startswith("instagram"):
        details = caption.make(version.content, ad.domain, ad.product, language)
        written = (details["caption"] if text is None else text).strip()
        text = caption.final(details, written)
        extra = {"caption": written, "hashtags": details["hashtags"], "link": details["link"], "alt_text": details["alt_text"]}
        if post.platform == instagram_publish.PLATFORM:
            # The Page's own location, or none: a location is never guessed.
            where = instagram_login.location(instagram_login.get(s, post.company_id))
            extra |= {"location_id": where["id"] if where else None, "location": where["name"] if where else None}
    else:
        text = text or f"{copy['headline']}\n{copy['primary_text']}"
    dry = adapters.is_dry_run(post.platform)
    post.attempts = 0
    if problems := adapter.check_limits(version.content["brief"]["poster_type"], text):
        post.status, post.error = "failed", "; ".join(problems)[:500]
        return
    payload: dict[str, Any] = {}
    # A real post is tried once: if the platform had published it before the answer was lost, a second try would post it twice.
    for _ in range(1 + data.platforms()["retries"] if dry else 1):
        post.attempts += 1
        try:
            asset = adapter.resize_asset(version.id, language, version.content["brief"]["poster_type"])
            payload = {"version_id": version.id, "company_id": post.company_id, "platform": post.platform,
                       "language": language, "text": text, **extra, "asset": asset}
            if dry:
                post_id, link = adapter.post(payload), None
            elif image is None:
                raise RuntimeError("A real Instagram post needs the picture, which the Instagram panel on the Ad Agent page "
                                   "and the Connect page draw. Post it from there")
            else:
                post_id, link = adapter.post_live(s, payload, image)
            payload["post_id"] = post_id
            post.payload, post.link, post.error = payload, link, None
            post.status, post.posted_at = ("dry_run" if dry else "posted"), now()
            log.info("%s saved: version %s, post id %s, link %s", "Dry run" if dry else "Post", version.id, post_id, link)
            return
        except Exception as exc:  # any adapter failure is shown to the user
            post.status, post.error = "failed", str(exc)[:500]
            if isinstance(exc, instagram_publish.Unconfirmed):  # it may be live: it must not be sent a second time
                post.payload = {**payload, "unconfirmed": True}
                return


def _can_send_again(post: m.StudioPost) -> bool:
    """A failed post can be tried again, unless the platform may have published it. So can a dry run, once the platform posts for real."""
    if post.status == "failed":
        return not (post.payload or {}).get("unconfirmed")
    return post.status == "dry_run" and not adapters.is_dry_run(post.platform)


def blocked(post: m.StudioPost | None) -> str | None:
    """Why this post cannot be sent again, or None when it can be (or was never sent)."""
    if post is None or _can_send_again(post):
        return None
    if (post.payload or {}).get("unconfirmed"):
        return "Instagram did not confirm the earlier post, so it was not sent again. Look on Instagram before posting it again"
    if post.status == "posting":
        return "This version is already being sent"
    return f"This version was already sent to: {post.platform}"


def _claim(s: Session, post: m.StudioPost) -> None:
    """Marks the post as under way and saves that at once, before anything is sent.

    Two requests for the same post, such as a double click, cannot both get past this: only one can write the row
    (a new row has a unique key, an old one is changed only if nobody changed it first). The other is refused.
    """
    busy = HTTPException(409, "This version is already being sent")
    if post.id is None:
        post.status = "posting"
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise busy from None
        return
    won = s.execute(update(m.StudioPost).where(m.StudioPost.id == post.id, m.StudioPost.status == post.status)
                    .values(status="posting").execution_options(synchronize_session=False)).rowcount
    s.commit()
    if won != 1:
        raise busy
    s.refresh(post)


def publish(s: Session, company: str, version_id: int, platforms: list[str], when: datetime | None, text: str | None = None,
            image: bytes | None = None, language: str | None = None) -> m.StudioAd:
    """Posts now or schedules it. `text`, `image` and `language` choose the wording and picture, and are only for posting now."""
    version, ad = get_version(s, company, version_id)
    if version.status != "approved" or version.number != ad.current_version:
        raise HTTPException(409, "Only the approved current version can be posted")
    if unknown := [p for p in platforms if p not in data.platforms()["platforms"]]:
        raise HTTPException(422, f"Unknown platform: {', '.join(unknown)}")
    if language is not None and language not in version.content["languages"]:
        raise HTTPException(422, f"This ad has no {language} wording")
    if when is not None and when.tzinfo is not None:
        when = when.astimezone(UTC).replace(tzinfo=None)
    scheduled = when is not None and when > now()
    if scheduled and (text is not None or image is not None or language is not None):
        raise HTTPException(422, "Your own wording, language and picture can only be used when posting now")
    if scheduled and (live := [p for p in platforms if not adapters.is_dry_run(p)]):
        raise HTTPException(422, f"A real post to {', '.join(live)} cannot be scheduled yet: post it from the Instagram panel or the Connect page")
    rows = s.scalars(select(m.StudioPost).where(m.StudioPost.company_id == company, m.StudioPost.version_id == version_id))
    existing = {p.platform: p for p in rows}
    if done := [p for p in platforms if blocked(existing.get(p))]:
        raise HTTPException(409, blocked(existing[done[0]]) if len(done) == 1 else f"This version was already sent to: {', '.join(done)}")
    for platform in dict.fromkeys(platforms):
        post = existing.get(platform) or m.StudioPost(company_id=company, version_id=version_id, platform=platform, status="scheduled", attempts=0)
        s.add(post)
        if scheduled:
            post.status, post.scheduled_at, post.error = "scheduled", when, None
            continue
        _claim(s, post)
        try:
            _send(s, post, version, ad, text, image, language)
        except Exception as exc:  # nothing was sent yet: leave the post free to be tried again
            post.status, post.error = "failed", str(exc)[:500]
            s.commit()
            raise
        s.commit()
    s.commit()
    return ad


def send_due(s: Session) -> int:
    query = select(m.StudioPost).where(m.StudioPost.status == "scheduled", m.StudioPost.scheduled_at <= now())
    due = list(s.scalars(query.with_for_update(skip_locked=True)))
    for post in due:
        version, ad = get_version(s, post.company_id, post.version_id)
        _send(s, post, version, ad)
    s.commit()
    return len(due)


def make_content(result: dict[str, Any], b: dict[str, Any], languages: list[str], variant: int) -> dict[str, Any]:
    best = result["best"][languages[0]]
    problems = safety.platform_problems(b["channel"], b["poster_type"], f"{best['headline']}\n{best['primary_text']}")
    return {**result, "brief": b, "languages": languages, "variant": variant, "channel_problems": problems}
