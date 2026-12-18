import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cargoflow_shared.logging import get_correlation_id, new_correlation_id


class EventType(StrEnum):
    SCHEDULE_DAILY = "schedule.daily"
    SCHEDULE_WEEKLY = "schedule.weekly"
    SCHEDULE_BIWEEKLY = "schedule.biweekly"
    ACCOUNT_READY = "account.ready"
    LEAD_CREATED = "lead.created"
    LEAD_REPLY_RECEIVED = "lead.reply_received"
    LEAD_SCORED = "lead.scored"
    LEAD_HANDOFF = "lead.handoff"
    AGENT_ALERT = "agent.alert"
    LEAD_HANDOFF_READY = "lead.handoff_ready"
    LEAD_DELETION_REQUESTED = "lead.deletion_requested"
    LEAD_DATA_DELETED = "lead.data_deleted"
    AD_DRAFT_READY = "ad.draft_ready"
    SEQUENCE_DRAFT_READY = "sequence.draft_ready"
    APPROVAL_DECIDED = "approval.decided"
    WA_MESSAGE_IN = "wa.message_in"
    CALL_REQUESTED = "call.requested"
    CALL_COMPLETED = "call.completed"
    HANDOFF_REQUESTED = "handoff.requested"
    HANDOFF_ACCEPTED = "handoff.accepted"
    HANDOFF_ESCALATED = "handoff.escalated"
    CLOSING_REQUESTED = "closing.requested"
    PROPOSAL_DRAFT_READY = "proposal.draft_ready"
    REPORT_POSTED = "report.posted"


class Event(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: EventType
    source: str
    payload: dict[str, Any] = Field(default_factory=dict)
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    # Pass a key derived from the cause (e.g. a webhook message id) to dedupe re-publishes.
    idempotency_key: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    correlation_id: str = Field(default_factory=lambda: get_correlation_id() or new_correlation_id())
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
