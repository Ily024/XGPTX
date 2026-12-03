from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from xgpt_os._pydantic_compat import (
    BaseModel,
    Field,
    field_validator,
    model_config,
)


class MissionMode(StrEnum):
    ASSISTANT = "assistant"
    PLAN = "plan"


class MissionStatus(StrEnum):
    QUEUED = "queued"
    CLASSIFYING = "classifying"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    BLOCKED_PROVIDER = "blocked_provider"
    AWAITING_REVIEW = "awaiting_review"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CapabilityState(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_INSTALLED = "NOT_INSTALLED"
    PERMISSION_REQUIRED = "PERMISSION_REQUIRED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    DISCONNECTED = "DISCONNECTED"
    UNSUPPORTED = "UNSUPPORTED"
    DEGRADED = "DEGRADED"
    UNKNOWN = "UNKNOWN"
    DISABLED = "DISABLED"
    ERROR = "ERROR"
    UNVERIFIED = "UNVERIFIED"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    RESTRICTED = "RESTRICTED"


class MissionCreate(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    intent: str = Field(min_length=1, max_length=20_000)
    mode: MissionMode = MissionMode.ASSISTANT
    title: str | None = Field(default=None, max_length=160)
    use_memory: bool = False

    @field_validator("intent")
    @classmethod
    def intent_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("intent must not be blank")
        return value.strip()


class MemoryCreate(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    category: Literal["preference", "project", "workflow", "failure", "note"] = "note"
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=12_000)
    tags: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("tags")
    @classmethod
    def tags_are_bounded(cls, values: list[str]) -> list[str]:
        result = [tag.strip()[:64] for tag in values if tag.strip()]
        if len(result) > 12:
            raise ValueError("at most 12 tags are allowed")
        return result


class PlanStep(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(min_length=1, max_length=1_200)
    required_capabilities: list[str] = Field(default_factory=list, max_length=12)
    risk: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False


class MissionPlan(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    goal: str = Field(min_length=1, max_length=1_000)
    steps: list[PlanStep] = Field(...)
    open_questions: list[str] = Field(default_factory=list, max_length=5)
    risk: RiskLevel = RiskLevel.LOW

    @field_validator("steps")
    @classmethod
    def steps_are_bounded(cls, values: list[PlanStep]) -> list[PlanStep]:
        if not values or len(values) > 12:
            raise ValueError("steps must contain between 1 and 12 items")
        return values


class MissionSummary(BaseModel):
    id: str
    title: str
    intent: str
    mode: MissionMode
    status: MissionStatus
    language: str
    task_kind: str
    provider_id: str | None = None
    model_id: str | None = None
    result: str | None = None
    failure_reason: str | None = None
    plan: MissionPlan | None = None
    created_at: datetime
    updated_at: datetime


class MissionEvent(BaseModel):
    id: int
    mission_id: str
    event_type: str
    message: str
    data: dict[str, object]
    created_at: datetime


class MemoryRecord(BaseModel):
    id: str
    category: str
    title: str
    content: str
    tags: list[str]
    source: str
    created_at: datetime
    updated_at: datetime


class CapabilityRecord(BaseModel):
    id: str
    name: str
    description: str
    adapter: str
    state: CapabilityState
    permission_state: str
    required_platform: str
    required_permissions: list[str]
    supported_operations: list[str]
    risk: RiskLevel
    user_consent: str
    last_checked_at: datetime | None = None
    last_successful_test_at: datetime | None = None
    failure_reason: str | None = None


class ProviderSummary(BaseModel):
    id: str
    name: str
    model: str
    tasks: list[str]
    cost_class: Literal["free", "paid", "unknown"]
    cost_evidence_url: str | None = None
    configured: bool
    credential_configured: bool
    catalog_verified: bool = False
    state: Literal["NOT_CONFIGURED", "UNVERIFIED", "AVAILABLE", "DEGRADED"]
    last_checked_at: datetime | None = None
    last_successful_check_at: datetime | None = None
    last_successful_request_at: datetime | None = None
    failure_reason: str | None = None


class AuthPairRequest(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    pairing_code: str = Field(min_length=8, max_length=128)


class AuthStatus(BaseModel):
    authenticated: bool
    expires_at: datetime | None = None


class SystemStatus(BaseModel):
    service: str
    version: str
    runtime_state: Literal["RUNNING"]
    bind: str
    port: int
    database_state: Literal["AVAILABLE", "ERROR"]
    provider_state: str
    uptime_seconds: float


class ActionExecuteRequest(BaseModel):
    model_config = model_config(extra="forbid")

    params: dict[str, object] = Field(default_factory=dict)
    approval_id: str | None = Field(default=None, max_length=128)


class ActionApprovalConfirm(BaseModel):
    model_config = model_config(extra="forbid")

    action_id: str = Field(min_length=1, max_length=80)
    params: dict[str, object] = Field(default_factory=dict)


class ProviderPresetRequest(BaseModel):
    model_config = model_config(extra="forbid", str_strip_whitespace=True)

    preset: Literal["freetoken", "ollama", "groq", "gemini", "openrouter", "github"] = "freetoken"
    model: str | None = Field(default=None, max_length=160)
    api_key: str | None = Field(default=None, max_length=256)
