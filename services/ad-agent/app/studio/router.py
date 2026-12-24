"""HTTP API under /studio. The gateway authenticates and stamps x-user and x-company-id."""
import logging
from collections.abc import Iterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.catalog import load_catalog
from app.models import AdDraft
from app.social import adapters
from app.social import accounts as social_accounts
from app.social import instagram_login, instagram_native
from app.studio import ai, autopost, chat, creative, data, photos, poster, service, wording
from app.studio import models as m

router = APIRouter(prefix="/studio", tags=["ad studio"])
log = logging.getLogger(__name__)
Language = Literal["english", "tamil", "hindi"]


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.get_engine()) as session:
        yield session


class Who(BaseModel):
    company: str
    user: str


def who(x_company_id: str = Header("default"), x_user: str = Header("local")) -> Who:
    return Who(company=x_company_id, user=x_user)


class AdRequest(BaseModel):
    domain: str
    product: str = Field(min_length=1, max_length=60)
    poster_type: str
    season: str | None = None
    languages: list[Language] = Field(default_factory=lambda: list(data.LANGUAGES), min_length=1)
    channel: str = "facebook"
    tone: Literal["emotional", "practical", "urgent"] = "practical"
    length: Literal["normal", "shorter"] = "normal"
    company_name: str = Field("", max_length=40)


def _validate(body: AdRequest) -> None:
    domain = data.domains().get(body.domain)
    if domain is None:
        raise HTTPException(404, "Unknown domain")
    if domain["status"] != "ready" or not domain["products"]:
        raise HTTPException(422, f"{domain['names']['english']} has no products yet: to be added")
    if not body.product.strip():
        raise HTTPException(422, "Name the product to advertise")
    if body.poster_type not in data.poster_types():
        raise HTTPException(422, "Unknown poster type")
    if body.season is not None and body.season not in data.seasons():
        raise HTTPException(422, "Unknown season")
    if body.channel not in data.platforms()["platforms"]:
        raise HTTPException(422, "Unknown channel")
    if body.poster_type == "testimonial" and data.testimonial(body.product) is None:
        raise HTTPException(422, "A testimonial needs the customer's written approval in the product file")


async def _build(request: Request, body: AdRequest, w: Who, ad_id: int | None = None, variant: int = 0) -> int:
    """Runs the wording process and stores the result as a new version. Returns the ad id."""
    _validate(body)
    b = wording.brief(body.domain, body.product, body.poster_type, body.season, body.channel, body.tone, body.length, body.company_name.strip())
    entry = creative.for_brief(b)
    try:
        if entry and set(body.languages) <= set(entry):  # already written: no AI call
            concepts, source = wording.template_concepts(b), "mock"
        else:
            asked = {**b, "english_ad": entry["english"]} if entry else b
            try:
                concepts, source = await ai.write_concepts(asked, request.app.state.studio_kit)
            except Exception:
                # The AI is down or out of money: the ad is still made, from the plain template words.
                log.exception("the AI could not write the ad, using template words")
                concepts, source = wording.template_concepts(b), "mock"
        result = wording.choose(concepts, b)
    except wording.UnsafeCopy as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        log.exception("ad copy generation failed")
        raise HTTPException(502, "Could not generate the ad copy") from None
    if entry:
        result = creative.apply(result, entry)
    if body.poster_type == "product":  # the only layout built around a photograph
        if made := await photos.make(body.product, b["domain"], variant, request.app.state.studio_kit):
            b = {**b, "photo": made}

    def save() -> int:
        with Session(request.app.state.get_engine()) as s:
            ad = m.StudioAd(company_id=w.company) if ad_id is None else service.get_ad(s, w.company, ad_id)
            for key in ("domain", "product", "poster_type", "season", "channel", "tone"):
                setattr(ad, key, getattr(body, key))
            content = service.make_content(result, b, list(body.languages), variant)
            service.add_version(s, ad, content, source, w.user)
            return ad.id

    return await run_in_threadpool(save)


def _view(request: Request, company: str, ad_id: int) -> dict[str, Any]:
    with Session(request.app.state.get_engine()) as s:
        return service.view(s, service.get_ad(s, company, ad_id))


@router.get("/options")
def options(language: Language = "english") -> dict[str, Any]:
    t = data.i18n(language)
    rules = data.platforms()
    return {
        "ui": t["ui"],
        "domains": [{"id": d["id"], "name": d["names"][language], "status": d["status"], "risk": d["risk"],
                     "products": d["products"]} for d in data.domains().values()],
        "poster_types": [{"id": k, "name": v} for k, v in t["poster_types"].items()],
        "sizes": [{"id": k, "width": w, "height": h} for k, (w, h) in rules["sizes"].items()],
        "platforms": [{"id": k, "name": v["name"], "connected": adapters.get_adapter(k).connect()}
                      for k, v in rules["platforms"].items()],
        "dry_run": adapters.DRY_RUN,
    }


@router.get("/accounts")
def accounts(session: Session = Depends(get_session), w: Who = Depends(who)) -> list[dict[str, Any]]:
    """The social accounts added to the Ad Agent, with their status. No secret is ever returned."""
    return social_accounts.accounts({instagram_login.PLATFORM: instagram_login.public(instagram_login.get(session, w.company))})


@router.get("/connect/instagram")
def instagram_status(session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    """Is the Instagram app set up, and is the admin logged in to Instagram? The token is never part of the answer."""
    return instagram_native.status(session, w.company)


class LoginStart(BaseModel):
    popup: bool = False  # the login runs in a popup window, and the page stays where it is


@router.post("/connect/instagram/login")
def instagram_login_start(body: LoginStart | None = None, w: Who = Depends(who)) -> dict[str, str]:
    """The instagram.com login address. The page sends the browser (or a popup window) there."""
    try:
        return {"url": instagram_native.login_url(w.company, w.user, popup=bool(body and body.popup))}
    except instagram_login.LoginError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/connect/instagram")
def instagram_disconnect(session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    instagram_login.remove(session, w.company)
    return instagram_login.status(session, w.company)


@router.get("/connect/instagram/ads")
def instagram_ads(session: Session = Depends(get_session), w: Who = Depends(who)) -> list[dict[str, Any]]:
    """The ads whose current version is approved, and so can be posted."""
    return autopost.items(session, w.company)


@router.get("/connect/instagram/versions/{version_id}")
def instagram_details(version_id: int, language: str | None = None, session: Session = Depends(get_session),
                      w: Who = Depends(who)) -> dict[str, Any]:
    """The caption, hashtags, link, location and alt text an approved version would be posted with, in one language."""
    return autopost.details(session, w.company, version_id, language)


class InstagramPost(BaseModel):
    language: str | None = None  # the wording to post: one of the ad's languages
    caption: str = Field(max_length=10_000)
    confirm: bool = False  # the page sets this only after the admin has confirmed
    image: str | None = Field(default=None, max_length=12_000_000)  # the poster as a JPEG (base64), for a real post


@router.post("/connect/instagram/versions/{version_id}/post")
def instagram_post(version_id: int, body: InstagramPost, session: Session = Depends(get_session),
                   w: Who = Depends(who)) -> dict[str, Any]:
    """Posts one approved version, once. A dry run (logged, not posted) unless POST_MODE=live is set."""
    login = instagram_login.get(session, w.company)
    if login is None:
        raise HTTPException(409, "Log in to Instagram first")
    try:
        instagram_login.access_token(login)  # can the saved login still be read? If not, nothing is posted
    except instagram_login.LoginError as exc:
        raise HTTPException(409, str(exc)) from None
    if not body.confirm:
        raise HTTPException(409, "Confirm the post first")
    return autopost.post_one(session, w.company, version_id, body.language, body.caption, body.image)


@router.get("/ads")
def ads(session: Session = Depends(get_session), w: Who = Depends(who)) -> list[dict[str, Any]]:
    query = select(m.StudioAd).where(m.StudioAd.company_id == w.company).order_by(m.StudioAd.id.desc()).limit(30)
    return [service.view(session, ad) for ad in session.scalars(query)]


@router.get("/ads/{ad_id}")
def one_ad(ad_id: int, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    return service.view(session, service.get_ad(session, w.company, ad_id))


@router.post("/ads", status_code=201)
async def create(request: Request, body: AdRequest, w: Who = Depends(who)) -> dict[str, Any]:
    ad_id = await _build(request, body, w)
    return await run_in_threadpool(_view, request, w.company, ad_id)


@router.post("/drafts/{draft_id}")
async def for_draft(request: Request, draft_id: int, w: Who = Depends(who)) -> dict[str, Any]:
    """The poster version of an ad saved by the 'Generate ad' button or the chat. Made once, then reused."""

    def load() -> tuple[int | None, AdDraft]:
        with Session(request.app.state.get_engine()) as s:
            draft = s.get(AdDraft, draft_id)
            if draft is None or draft.company_id != w.company:
                raise HTTPException(404, "Unknown draft")
            return service.ad_for_draft(s, w.company, draft_id), draft

    ad_id, draft = await run_in_threadpool(load)
    if ad_id is not None:
        return await run_in_threadpool(_view, request, w.company, ad_id)

    category = load_catalog().get(draft.category_id)
    product = draft.product or (category.name if category else draft.category_id)
    domain = next(
        (k for k, d in data.domains().items() if draft.product in d["products"] or draft.category_id in d["categories"]),
        "sales_marketing",  # company-wide ad styles belong to no product domain
    )
    b = wording.brief(domain, product, "product", None, "facebook", "practical", "normal")
    copies = {language: {k: draft.content[language][k] for k in wording.Copy.model_fields} for language in data.LANGUAGES}
    source = draft.copy_source
    if service.check_copy(b, copies):  # too long or an unsafe claim: write it again within the rules
        try:
            concepts, source = await ai.write_concepts(b, request.app.state.studio_kit)
            result = wording.choose(concepts, b)
        except wording.UnsafeCopy as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            log.exception("ad copy generation failed")
            raise HTTPException(502, "Could not generate the ad copy") from None
    else:
        result = {"best": {"name": "saved", **copies}, "alternates": [], "dropped": []}

    def save() -> dict[str, Any]:
        with Session(request.app.state.get_engine()) as s:
            ad = m.StudioAd(company_id=w.company, domain=domain, product=product, poster_type="product",
                            season=None, channel="facebook", tone="practical")
            content = {**service.make_content(result, b, list(data.LANGUAGES), 0), "draft_id": draft_id}
            service.add_version(s, ad, content, source, w.user)
            if draft.status == "rejected":
                service.reject(s, w.company, service.view(s, ad)["versions"][0]["version_id"], "Rejected earlier")
            return service.view(s, ad)

    return await run_in_threadpool(save)


class Edit(BaseModel):
    language: Language
    headline: str = Field(min_length=1, max_length=100)
    primary_text: str = Field(min_length=1, max_length=300)
    cta: str = Field(min_length=1, max_length=30)


@router.post("/ads/{ad_id}/edit")
def edit(ad_id: int, body: Edit, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    """A hand edit becomes a new version, checked like any other copy."""
    ad = service.get_ad(session, w.company, ad_id)
    query = select(m.StudioVersion).where(m.StudioVersion.ad_id == ad.id, m.StudioVersion.number == ad.current_version)
    latest = session.scalars(query).one()
    copy = body.model_dump(exclude={"language"})
    content, source = latest.content, latest.source
    if problems := service.check_copy(content["brief"], {body.language: copy}):
        raise HTTPException(422, "; ".join(problems))
    content = {**content, "best": {**content["best"], body.language: copy}}
    service.add_version(session, ad, content, source, w.user)
    return service.view(session, ad)


class Review(BaseModel):
    language: Language


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class Publish(BaseModel):
    platforms: list[str] = Field(min_length=1)
    schedule_at: datetime | None = None


@router.post("/versions/{version_id}/review")
def review(version_id: int, body: Review, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    return service.view(session, service.review(session, w.company, version_id, body.language, w.user))


@router.post("/versions/{version_id}/approve")
def approve(version_id: int, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    return service.view(session, service.approve(session, w.company, version_id, w.user))


@router.post("/versions/{version_id}/reject")
def reject(version_id: int, body: Reason, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    return service.view(session, service.reject(session, w.company, version_id, body.reason))


@router.post("/versions/{version_id}/posts")
def publish(version_id: int, body: Publish, session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, Any]:
    return service.view(session, service.publish(session, w.company, version_id, body.platforms, body.schedule_at))


@router.get("/versions/{version_id}/poster")
def version_poster(version_id: int, language: Language = "english", size: str = "square", animated: bool = True,
                   session: Session = Depends(get_session), w: Who = Depends(who)) -> dict[str, str]:
    version, ad = service.get_version(session, w.company, version_id)
    if size not in data.platforms()["sizes"]:
        raise HTTPException(422, "Unknown size")
    content = version.content
    return {"svg": poster.render(
        domain=content["brief"].get("domain_id", ad.domain), poster_type=content["brief"]["poster_type"],
        product=content["brief"]["product"], copy=content["best"][language], language=language, size=size,
        variant=content["variant"], animated=animated, brand=content["brief"].get("brand", ""),
        picture=content["brief"].get("photo"))}


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    slots: dict[str, Any] = Field(default_factory=dict)
    ad_id: int | None = None


@router.post("/chat")
async def talk(request: Request, body: Message, w: Who = Depends(who)) -> dict[str, Any]:
    """Understands the request, asks one question if needed, otherwise builds the poster."""
    said = chat.understand(body.message, body.slots.get("domain"))
    # A button label says nothing about which language the customer writes, so keep the earlier one.
    language = chat.language_of(body.message)
    if language == "english" and body.slots.get("reply_language") in data.LANGUAGES:
        language = body.slots["reply_language"]
    reply = data.i18n(language)["reply"]

    previous: dict[str, Any] = {}
    variant = 0
    if body.ad_id is not None:
        current = await run_in_threadpool(_view, request, w.company, body.ad_id)
        content = current["versions"][0]["content"]
        previous = {k: current[k] for k in ("domain", "product", "poster_type", "season", "channel", "tone")}
        if previous["product"] not in data.domains()[previous["domain"]]["products"]:
            previous["custom_product"] = previous["product"]
        previous |= {"languages": content["languages"], "length": content["brief"]["length"],
                     "company_name": content["brief"].get("brand", "")}
        variant = content["variant"]

    follow = chat.follow_up(body.message)
    asked = body.slots.get("product") or any(follow.values())
    # A name that is not in any list is read by the AI, in whatever words the customer used.
    if "product" not in said and not asked:
        if found := await ai.read_request(body.message, request.app.state.studio_kit):
            said = {**said, **found}
            if "custom_product" in found and "domain" not in said:
                said["custom_product"] = found["custom_product"]
    changes = dict(said)
    if follow["shorter"]:
        changes["length"] = "shorter"
    if follow["picture"]:
        variant += 1
    new_ad = body.ad_id is None or ("product" in said and said["product"] != previous.get("product"))
    base = {} if new_ad and body.ad_id is not None else previous
    slots = {**base, **{k: v for k, v in body.slots.items() if v}, **changes, "reply_language": language}
    domain = data.domains().get(slots.get("domain") or "")
    if domain is None:
        slots.pop("domain", None)
    elif not domain["products"]:
        return {"reply": reply["to_be_added"].format(name=domain["names"][language]), "language": language,
                "slots": {"reply_language": language}}
    elif slots.get("product") not in [*domain["products"], slots.get("custom_product")]:
        slots.pop("product", None)
    # A written ad, or a product the customer named, needs no question about the poster type.
    product = slots.get("product", "")
    if not slots.get("poster_type") and product and (product == slots.get("custom_product")
                                                   or creative.lookup(slots.get("domain", ""), product)):
        slots["poster_type"] = "product"

    if question := chat.missing(slots):
        key, choices = question
        return {"reply": reply["ask_type" if key == "poster_type" else f"ask_{key}"], "language": language,
                "question": {"key": key, "choices": choices}, "slots": slots, "ad_id": body.ad_id}
    if slots["poster_type"] not in ("festival", "video_teaser"):
        slots["season"] = None
    if slots["poster_type"] == "testimonial" and data.testimonial(slots["product"]) is None:
        return {"reply": reply["need_testimonial"], "language": language, "slots": {**slots, "poster_type": None}}

    fields = {k: v for k, v in slots.items() if k in AdRequest.model_fields and v}
    target = None if new_ad else body.ad_id
    try:
        ad_id = await _build(request, AdRequest(**fields), w, target, variant)
    except ValueError:  # a slot sent by the client is not one of the allowed values
        raise HTTPException(422, "Invalid choice") from None
    except HTTPException as exc:
        if exc.status_code not in (422, 502):
            raise
        key = "unsafe" if "claim safety" in str(exc.detail) else "failed"
        return {"reply": reply[key], "language": language, "slots": slots, "ad_id": body.ad_id}
    view = await run_in_threadpool(_view, request, w.company, ad_id)
    text = reply["updated" if target else "created"]
    if view["versions"][0]["source"] == "mock":
        text += f" [{data.i18n(language)['ui']['mock_label']}]"
    return {"reply": text, "language": language, "slots": slots, "ad_id": ad_id, "ad": view}
