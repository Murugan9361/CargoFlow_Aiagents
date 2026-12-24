"""HTTP API of the Outreach Agent. The gateway serves it as /api/outreach/* and does the authentication.

The `pipeline` router serves the 11-tab page; the chat is the kit's standard chat (app.kit). Both run the
same operations (app.services.operations). This module holds the request dependencies and error handlers.
"""

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.services import drafting
from app.services.common import Conflict, NotEligible, NotFound
from app.services.runner import Runner

OWNER = "owner"  # the gateway's signed-in administrator


def get_runner(request: Request) -> Runner:
    return request.app.state.runner


def get_session(request: Request) -> Iterator[Session]:
    with Session(get_runner(request).engine) as session:
        yield session


RunnerDep = Annotated[Runner, Depends(get_runner)]
SessionDep = Annotated[Session, Depends(get_session)]


def who(actor: str | None) -> str:
    """The audit label: "owner (name@…)" when the page sent the signed-in person's label."""
    return f"{OWNER} ({actor})" if actor else OWNER


def signed_in(x_user: Annotated[str | None, Header()] = None) -> str:
    """The person the gateway signed in. It sets `x-user` on every request it forwards (never copied from the client).
    A call without it did not come through a sign-in, so it cannot approve anything: the Research Agent has no such
    header, which is how it cannot approve its own submissions."""
    person = (x_user or "").strip()
    if not person:
        raise HTTPException(status_code=401, detail="Approving needs a signed-in person.")
    return person[:100]


SignedIn = Annotated[str, Depends(signed_in)]


def install_error_handlers(app: FastAPI) -> None:
    def handler(status: int) -> Any:
        async def respond(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status)

        return respond

    for error, status in ((NotFound, 404), (Conflict, 409), (NotEligible, 422), (drafting.InvalidDraft, 422)):
        app.add_exception_handler(error, handler(status))
