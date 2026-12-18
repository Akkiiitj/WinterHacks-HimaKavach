from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class EvidenceStatus(str, Enum):
    """Seven-state epistemic status vocabulary for collectors and evidence records."""

    OBSERVED = "observed"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    MISSING = "missing"
    CONTRADICTORY = "contradictory"
    MANUAL_REVIEW = "manual_review"
    NOT_APPLICABLE = "not_applicable"


class EvidenceRecord(BaseModel):
    """Single deterministic provenance item emitted by a collector or extractor."""

    evidence_id: str
    collector: str
    signal_key: str  # Maps to SIGNAL_WEIGHTS key or 'discovery'
    status: EvidenceStatus
    source_url: str | None = None
    excerpt: str | None = None
    retrieved_at: datetime
    adapter_mode: Literal[
        "live",
        "user_supplied_claim",
        "user_observed_screen_text",
        "unavailable_integration",
        "manual_review",
    ] = "live"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CollectorOutcome(BaseModel):
    """Execution telemetry and summary for a single bounded collector."""

    collector: str
    status: EvidenceStatus
    duration_ms: float
    source_count: int = 0
    error: str | None = None
    records: list[EvidenceRecord] = Field(default_factory=list)
