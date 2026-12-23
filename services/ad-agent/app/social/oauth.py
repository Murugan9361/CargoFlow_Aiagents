"""Google OAuth callback. It only acknowledges the redirect: the code is not stored, logged, exchanged or echoed."""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

PAGE = (
    "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Google Business Profile</title></head>"
    "<body><p>Google Business Profile: callback received (not verified)</p></body></html>"
)


@router.get("/oauth/google/callback", response_class=HTMLResponse, include_in_schema=False)
def google_callback(code: str | None = None) -> HTMLResponse:
    """Accepts the `code` Google sends back and does nothing with it yet."""
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
