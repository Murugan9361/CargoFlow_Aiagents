"""Posting an approved ad to Instagram: the details the admin sees first, and the post itself.

Only the approved current version of an ad can be posted, and only once. Everything but the caption wording comes from
the approved ad itself: the hashtags from its product and domain, the link from its own button, the alt text from its
product and headline, the location from the Page. The admin may change the caption wording, and an edited caption goes
through the same claim checks as the ad itself, so editing cannot be a way around the approval.
"""
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.social import caption, instagram_login, instagram_publish
from app.studio import models as m
from app.studio import safety, service

PLATFORM = instagram_publish.PLATFORM


def _postable(s: Session, company: str, version_id: int) -> tuple[m.StudioVersion, m.StudioAd]:
    """The version and its ad, if this is the approved current version. Nothing else can be posted."""
    version, ad = service.get_version(s, company, version_id)
    if version.status != "approved" or version.number != ad.current_version:
        raise HTTPException(409, "Only the approved current version can be posted")
    return version, ad


def _language(version: m.StudioVersion, language: str | None) -> str:
    languages = version.content["languages"]
    if language is not None and language not in languages:
        raise HTTPException(422, f"This ad has no {language} wording")
    return language or languages[0]


def _post(s: Session, company: str, version_id: int) -> m.StudioPost | None:
    return s.scalar(select(m.StudioPost).where(m.StudioPost.company_id == company, m.StudioPost.version_id == version_id,
                                               m.StudioPost.platform == PLATFORM))


def details(s: Session, company: str, version_id: int, language: str | None = None) -> dict[str, Any]:
    """What the panel shows before posting: the caption, hashtags, link, location and alt text. After posting: how it went."""
    version, ad = _postable(s, company, version_id)
    language = _language(version, language)
    made = caption.make(version.content, ad.domain, ad.product, language)
    login = instagram_login.get(s, company)
    post = _post(s, company, version_id)
    sent = post.payload or {} if post is not None and post.status in ("dry_run", "posted") else None
    shown = {**made, "location": instagram_login.location(login)}
    if sent is not None:  # a post that went out shows what went out, not what would be made now
        text = sent.get("text", "")
        shown = {"language": sent.get("language", language), "caption": sent.get("caption", text),
                 "hashtags": sent.get("hashtags", []), "link": sent.get("link"), "alt_text": sent.get("alt_text", ""),
                 "location": {"id": sent["location_id"], "name": sent.get("location") or ""} if sent.get("location_id") else None}
        shown["suffix"] = text[len(shown["caption"]):] if text.startswith(shown["caption"]) else ""
    return {"ad_id": ad.id, "version_id": version.id, "product": ad.product, "domain": ad.domain, "languages": version.content["languages"],
            **shown, "written": made["caption"], "limit": instagram_publish.MAX_CAPTION,
            "connected": login is not None, "account": login.name or login.username if login is not None else None,
            "dry_run": instagram_publish.dry_run(), "live_problems": [] if instagram_publish.dry_run() else instagram_publish.problems(),
            "status": post.status if post else "waiting",
            "post_id": (post.payload or {}).get("post_id") if post else None, "post_link": post.link if post else None,
            "error": post.error if post else None}


def items(s: Session, company: str) -> list[dict[str, Any]]:
    """Every ad whose current version is approved, newest first. The panel asks for the details of each one itself."""
    out = []
    for ad in s.scalars(select(m.StudioAd).where(m.StudioAd.company_id == company).order_by(m.StudioAd.id.desc()).limit(100)):
        version = s.scalar(select(m.StudioVersion).where(m.StudioVersion.ad_id == ad.id, m.StudioVersion.number == ad.current_version))
        if version is not None and version.status == "approved":
            post = _post(s, company, version.id)
            out.append({"ad_id": ad.id, "version_id": version.id, "product": ad.product, "domain": ad.domain,
                        "languages": version.content["languages"], "status": post.status if post else "waiting"})
    return out


def problems(version: m.StudioVersion, text: str, made: dict[str, Any]) -> list[str]:
    """Why this caption cannot be posted. The caption the app wrote is trusted: it is the approved ad's own words."""
    if not text:
        return ["The caption is empty"]
    found = instagram_publish.caption_problems(caption.final(made, text))
    if found or text == made["caption"]:
        return found
    brief = version.content["brief"]
    claims = safety.violations(text, brief["approved_facts"], brief["product"])
    return [f"The caption makes a claim an ad may not make: {', '.join(claims)}"] if claims else []


def post_one(s: Session, company: str, version_id: int, language: str | None, text: str, image: str | None = None) -> dict[str, Any]:
    """Posts one approved ad with this caption, as a dry run unless POST_MODE is live.

    `image` is the poster as a JPEG (base64), drawn by the page. Only a real post needs it.
    """
    version, ad = _postable(s, company, version_id)
    language = _language(version, language)
    text = text.strip()
    if found := problems(version, text, caption.make(version.content, ad.domain, ad.product, language)):
        raise HTTPException(422, "; ".join(found))
    if why := service.blocked(_post(s, company, version_id)):  # once only: say so before anything else
        raise HTTPException(409, why)
    jpeg = None
    if not instagram_publish.dry_run():
        try:
            jpeg = instagram_publish.decode_image(image)
        except instagram_publish.PublishError as exc:
            raise HTTPException(422, str(exc)) from None
    service.publish(s, company, version_id, [PLATFORM], None, text=text, image=jpeg, language=language)
    return details(s, company, version_id, language)
