"""The Connect page's posting panel: the approved ads with the caption each one gets, and posting one of them.

The caption is written from the ad's own approved words. The admin may edit it before posting. An edited caption
goes through the same claim checks as the ad itself, so editing cannot be a way around the approval.
"""
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.social import caption, instagram_publish
from app.studio import models as m
from app.studio import safety, service

PLATFORM = instagram_publish.PLATFORM


def _item(s: Session, company: str, ad: m.StudioAd, version: m.StudioVersion) -> dict[str, Any]:
    post = s.scalar(select(m.StudioPost).where(m.StudioPost.company_id == company, m.StudioPost.version_id == version.id,
                                               m.StudioPost.platform == PLATFORM))
    written = caption.make(version.content, ad.domain, ad.product)
    sent = (post.payload or {}).get("text") if post is not None and post.status in ("dry_run", "posted") else None
    return {"ad_id": ad.id, "version_id": version.id, "product": ad.product, "domain": ad.domain,
            "language": version.content["languages"][0], "caption": sent or written, "written": written,
            "status": post.status if post else "waiting", "link": post.link if post else None,
            "error": post.error if post else None}


def items(s: Session, company: str) -> list[dict[str, Any]]:
    """Every ad whose current version is approved, newest first, with its caption and Instagram status."""
    out = []
    for ad in s.scalars(select(m.StudioAd).where(m.StudioAd.company_id == company).order_by(m.StudioAd.id.desc()).limit(100)):
        version = s.scalar(select(m.StudioVersion).where(m.StudioVersion.ad_id == ad.id, m.StudioVersion.number == ad.current_version))
        if version is not None and version.status == "approved":
            out.append(_item(s, company, ad, version))
    return out


def problems(version: m.StudioVersion, text: str, written: str) -> list[str]:
    """Why this caption cannot be posted. The caption the app wrote is trusted: it is the approved ad's own words."""
    found = instagram_publish.caption_problems(text)
    if found or text == written.strip():
        return found
    brief = version.content["brief"]
    claims = safety.violations(text, brief["approved_facts"], brief["product"])
    return [f"The caption makes a claim an ad may not make: {', '.join(claims)}"] if claims else []


def post_one(s: Session, company: str, version_id: int, text: str, image: str | None = None) -> dict[str, Any]:
    """Posts one approved ad with this caption, as a dry run unless Instagram posting is switched on.

    `image` is the poster as a JPEG (base64), drawn by the page. Only a real post needs it.
    """
    version, ad = service.get_version(s, company, version_id)
    text = text.strip()
    if found := problems(version, text, caption.make(version.content, ad.domain, ad.product)):
        raise HTTPException(422, "; ".join(found))
    jpeg = None
    if not instagram_publish.dry_run():
        try:
            jpeg = instagram_publish.decode_image(image)
        except instagram_publish.PublishError as exc:
            raise HTTPException(422, str(exc)) from None
    service.publish(s, company, version_id, [PLATFORM], None, text=text, image=jpeg)
    return _item(s, company, ad, version)
