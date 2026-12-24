"""Who is acting. The gateway signs the person in and sends their login in the `x-user` header; it is set there from the
signed-in user, never copied from the browser. An approval records that person, not a fixed word."""

from contextvars import ContextVar

from fastapi import Request

DEFAULT = "owner"  # a call that did not come through the gateway (a script, a restart)
current: ContextVar[str] = ContextVar("research_actor", default=DEFAULT)


def clean(raw: str | None) -> str:
    text = "".join(ch for ch in (raw or "") if ch.isprintable()).strip()
    return text[:64] or DEFAULT


async def set_from(request: Request) -> None:
    """A dependency of the router: every request, and the chat turn it starts, knows who is acting."""
    current.set(clean(request.headers.get("x-user")))
