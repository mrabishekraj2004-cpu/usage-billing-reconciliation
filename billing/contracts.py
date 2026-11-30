"""Typed, strict request contracts for the versioned billing API."""
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator


class RequestContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportBatchRequest(RequestContract):
    kind: Literal["account", "event", "rate", "invoice_line"]
    records: list[dict[str, Any]] = Field(max_length=100)


class ReconciliationRequest(RequestContract):
    issuer: StrictStr = Field(min_length=1)
    invoice_id: StrictStr = Field(min_length=1)
    as_known_at: datetime | None = None

    @field_validator("as_known_at")
    @classmethod
    def require_aware_history_cutoff(cls, value):
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("as_known_at must include a UTC offset")
            return value.astimezone(timezone.utc)
        return value


class ProposalPreviewRequest(RequestContract):
    expected_evidence_digest: StrictStr = Field(min_length=1)


class DecisionRequest(RequestContract):
    decision: Literal["approve", "reject"]
    request_key: StrictStr = Field(min_length=1)
    expected_proposal_hash: StrictStr = Field(min_length=1)


class PeriodCloseRequest(RequestContract):
    request_key: StrictStr = Field(min_length=1)


class LedgerReversalRequest(RequestContract):
    request_key: StrictStr = Field(min_length=1)


class InvestigationRequest(RequestContract):
    evidence_digest: StrictStr = Field(min_length=1)


def contract_payload(contract: RequestContract) -> dict[str, Any]:
    return contract.model_dump(mode="python")


class RuleVersionRequest(RequestContract):
    rule_code: Literal["WRONG_RATE"]
    supersedes_version: int = Field(ge=1)
    effective_from: datetime
    minimum_difference_minor: int = Field(ge=1)

    @field_validator("effective_from")
    @classmethod
    def require_aware_effective_from(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("effective_from must include a UTC offset")
        return value.astimezone(timezone.utc)


class ApprovalPolicyVersionRequest(RequestContract):
    currency: StrictStr = Field(min_length=3, max_length=3)
    supersedes_version: int = Field(ge=1)
    effective_from: datetime
    single_approval_limit_minor: int = Field(ge=0)
    high_value_required_approvals: int = Field(ge=2, le=5)
    escalation_after_seconds: int = Field(ge=60, le=2592000)

    @field_validator("currency")
    @classmethod
    def require_upper_currency(cls, value):
        if not value.isalpha() or value != value.upper():
            raise ValueError("currency must be an uppercase ISO code")
        return value

    @field_validator("effective_from")
    @classmethod
    def require_aware_effective_from(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("effective_from must include a UTC offset")
        return value.astimezone(timezone.utc)


class WebhookSubscriptionRequest(RequestContract):
    endpoint_url: StrictStr = Field(min_length=1,max_length=2048)
    event_types: list[Literal[
        "billing.adjustment.approved.v1",
        "billing.adjustment.rejected.v1",
    ]] = Field(min_length=1,max_length=2)

    @field_validator("event_types")
    @classmethod
    def require_unique_event_types(cls,value):
        if len(value)!=len(set(value)):
            raise ValueError("event_types cannot contain duplicates")
        return value
