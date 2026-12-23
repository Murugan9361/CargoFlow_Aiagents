"""Google and Meta OAuth callbacks. They only acknowledge the redirect: the code is not stored, logged, exchanged or echoed."""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()


def _page(title: str, text: str) -> str:
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title}</title></head>"
            f"<body><p>{text}</p></body></html>")


PAGE = _page("Google Business Profile", "Google Business Profile: callback received (not verified)")
META_PAGE = _page("Meta", "Meta: callback received (not verified)")
INSTAGRAM_PAGE = _page("Instagram", "Instagram: callback received (not verified)")
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@router.get("/oauth/google/callback", response_class=HTMLResponse, include_in_schema=False)
def google_callback(code: str | None = None) -> HTMLResponse:
    """Accepts the `code` Google sends back and does nothing with it yet."""
    return HTMLResponse(PAGE, headers=HEADERS)


@router.get("/oauth/meta/callback", response_class=HTMLResponse, include_in_schema=False)
def meta_callback(code: str | None = None, state: str | None = None) -> HTMLResponse:
    """Accepts the `code` Meta sends back and does nothing with it yet.

    Facebook and Instagram share this address. A `state` that starts with "instagram" means the Instagram flow
    sent the user here. The state is only read for that, never stored or shown.
    """
    page = INSTAGRAM_PAGE if (state or "").lower().startswith("instagram") else META_PAGE
    return HTMLResponse(page, headers=HEADERS)
