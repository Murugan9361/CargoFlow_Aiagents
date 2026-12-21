from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException

from app import analytics
from app.kit import kit
from cargoflow_shared.agent_kit import ActionError

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/funnel")
async def get_funnel() -> dict[str, Any]:
    return analytics.funnel(await analytics.fetch_outboxes())


@router.get("/lost")
async def get_lost() -> dict[str, Any]:
    return analytics.lost(await analytics.fetch_outboxes())


@router.get("/fixes")
async def get_fixes() -> list[dict[str, Any]]:
    return analytics.fixes(await analytics.fetch_outboxes())


@router.get("/ab")
async def get_ab() -> dict[str, Any]:
    # No agent exposes A/B test data yet, so there is nothing honest to show.
    return {"tests": [], "message": "No A/B tests recorded yet."}


@router.post("/report", status_code=201)
async def make_report() -> dict[str, Any]:
    text = analytics.report_text(await analytics.fetch_outboxes())
    try:
        return kit.save_work_item("report", "Weekly report", {"text": text, "posted": False})
    except ActionError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/report/{item_id}/post")
async def post_report(item_id: int) -> dict[str, Any]:
    def load(s: Any) -> dict[str, Any]:
        row = s.get(kit.m.WorkItem, item_id)
        if row is None or row.kind != "report":
            raise HTTPException(404, "No such report")
        if row.status != "approved":
            raise HTTPException(409, "Approve the report before posting it to Slack.")
        return {"text": row.content.get("text", "")}

    text = (await kit.db(load))["text"]
    res = await analytics.post_to_slack(text)

    def save(s: Any) -> dict[str, Any]:
        row = s.get(kit.m.WorkItem, item_id)
        row.content = {**row.content, "posted": res["posted"], "mock": res["mock"], "note": res["note"],
                       "posted_at": datetime.now(UTC).replace(tzinfo=None).isoformat()}
        row.status = "done"
        kit.audit(s, "agent", "report.post", id=item_id, mock=res["mock"])
        return kit.work_item_view(row)

    return await kit.db(save)
