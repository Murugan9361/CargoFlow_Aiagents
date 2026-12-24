"""The Test connection button: one tiny model call, then the account's credits or limits when the provider reports them.

Registered before the shared kit's routes, so this answer wins over its plain one. The key is never in the answer.
"""

from typing import Any

from fastapi import APIRouter

from cargoflow_shared.agent_kit.router import ACTOR
from cargoflow_shared.llm.providers import ProviderError

from app import modelerr, modelstate
from app.config import ModelSettings
from app.kit import kit

router = APIRouter(prefix="/agent", tags=["settings"])


@router.post("/secret/test")
async def test_secret() -> dict[str, Any]:
    settings = ModelSettings.from_env()
    provider = await kit.db(kit.make_provider)
    if provider.is_mock:
        await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=True, mode="mock"))
        return {"ok": True, "mode": "mock", "message": "No key set, running in mock mode. Nothing was sent."}
    base = {"mode": "live", "max_tokens": settings.max_tokens, "base_url": settings.base_url or None}
    try:
        await provider.ping()
    except ProviderError as exc:
        failure = modelerr.from_exception(exc)
        await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=False, kind=failure.kind))
        return {**base, "ok": False, "kind": failure.kind, "message": failure.message}
    credits = None
    try:
        credits = await provider.account()
    except Exception:  # the credit lookup is a bonus: the key itself already worked
        credits = None
    await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=True))
    modelstate.clear()
    return {
        **base,
        "ok": True,
        "kind": "ok",
        "message": f"{provider.name} accepted the key for {provider.model}.",
        "credits": credits,
    }
