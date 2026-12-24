"""Google and Meta OAuth callbacks.

Google's only acknowledges the redirect. Meta's finishes an Instagram login that the Connect page started (the Page
token is stored encrypted); anything else is only acknowledged: the code is not stored, logged, exchanged or echoed.
"""
import base64
import hashlib
from html import escape
from urllib.parse import urlparse

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.social import instagram_login, instagram_native

router = APIRouter()


def _page(title: str, text: str) -> str:
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title}</title></head>"
            f"<body><p>{text}</p></body></html>")


PAGE = _page("Google Business Profile", "Google Business Profile: callback received (not verified)")
META_PAGE = _page("Meta", "Meta: callback received (not verified)")
INSTAGRAM_PAGE = _page("Instagram", "Instagram: callback received (not verified)")
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

# The popup window tells the page that opened it how the login went, then closes itself. Nothing in the message is a secret.
POPUP_SCRIPT = (
    '(function(){var d=document.body.dataset;'
    'try{if(window.opener)window.opener.postMessage({type:"cargoflow:instagram-login",ok:d.ok==="1",message:d.message},d.origin)}catch(e){}'
    'if(d.ok==="1")setTimeout(function(){window.close()},800)})()'
)
POPUP_HEADERS = {**HEADERS, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; script-src 'sha256-"
                 + base64.b64encode(hashlib.sha256(POPUP_SCRIPT.encode()).digest()).decode() + "'"}


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def popup_page(outcome: instagram_login.Outcome) -> str:
    """What the login popup shows when Meta sends the admin back. Every value is escaped, and the script is fixed."""
    title = "Instagram connected" if outcome.ok else "Instagram login failed"
    text = "You can close this window." if outcome.ok else outcome.message
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{escape(title)}</title></head>"
            f"<body data-ok=\"{int(outcome.ok)}\" data-origin=\"{escape(_origin(instagram_login.frontend_url()), quote=True)}\" "
            f"data-message=\"{escape(text, quote=True)}\"><h1>{escape(title)}</h1><p>{escape(text)}</p>"
            f"<script>{POPUP_SCRIPT}</script></body></html>")


@router.get("/oauth/google/callback", response_class=HTMLResponse, include_in_schema=False)
def google_callback(code: str | None = None) -> HTMLResponse:
    """Accepts the `code` Google sends back and does nothing with it yet."""
    return HTMLResponse(PAGE, headers=HEADERS)


@router.get("/oauth/meta/callback", response_class=HTMLResponse, include_in_schema=False)
def meta_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None) -> Response:
    """Where Meta sends the admin back after logging in.

    A `state` we issued from the Connect page finishes that login. A login that ran in a popup gets a small page that
    reports back to the Connect page and closes; any other login sends the browser back to the Connect page.
    Anything else is only acknowledged: nothing is stored, shown or echoed.
    Facebook and Instagram share this address, and a `state` starting with "instagram" gets the Instagram page.
    """
    if (claimed := instagram_login.take_state(state)) is not None:
        with Session(request.app.state.get_engine()) as session:
            outcome = instagram_login.complete(session, claimed, code, error)
        if claimed.popup:
            return HTMLResponse(popup_page(outcome), headers=POPUP_HEADERS)
        return RedirectResponse(instagram_login.back_to_page(outcome), status_code=303, headers=HEADERS)
    page = INSTAGRAM_PAGE if (state or "").lower().startswith("instagram") else META_PAGE
    return HTMLResponse(page, headers=HEADERS)


@router.get("/oauth/instagram/callback", response_class=HTMLResponse, include_in_schema=False)
def instagram_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None) -> Response:
    """Where Instagram sends the admin back after logging in on instagram.com (Instagram Login, no Facebook).

    The same rules as the Meta callback: only a `state` we issued finishes a login, a popup gets a small page that reports
    back and closes, and anything else is only acknowledged. The code is never stored, logged or echoed.
    """
    if (claimed := instagram_login.take_state(state)) is not None:
        with Session(request.app.state.get_engine()) as session:
            outcome = instagram_native.complete(session, claimed, code, error)
        if claimed.popup:
            return HTMLResponse(popup_page(outcome), headers=POPUP_HEADERS)
        return RedirectResponse(instagram_login.back_to_page(outcome), status_code=303, headers=HEADERS)
    return HTMLResponse(INSTAGRAM_PAGE, headers=HEADERS)
