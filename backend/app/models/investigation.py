from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field

from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.graph import EvidenceGraphPayload


RiskBand = Literal["lower_observed_risk", "caution", "high_risk", "insufficient_evidence"]
CoverageBand = Literal["insufficient_evidence", "moderate_coverage", "high_coverage"]
FundraiserType = Literal[
    "registered_ngo",
    "informal_community_group",
    "individual_fundraiser",
    "event_based_fundraiser",
    "emergency_fundraiser",
    "unknown",
]


class FundraiserClassification(BaseModel):
    """Deterministic classification governing check applicability without affecting risk directly."""

    fundraiser_type: FundraiserType = "unknown"
    classification_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    claims_formal_registration: bool = False
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    explanation: str = ""


class ParsedUpiClaim(BaseModel):
    """Deterministic extraction result from QR image or pasted UPI URI."""

    input_type: Literal["qr_image", "upi_uri"]
    raw_uri: str
    pa: str
    pn: str | None = None
    mc: str | None = None
    am: str | None = None
    tn: str | None = None
    supplied_campaign_url: str | None = None
    user_observed_screen_text: str | None = None
    parse_warnings: list[str] = Field(default_factory=list)


class SignalAssessment(BaseModel):
    """Deterministic score breakdown for one risk-engine component."""

    signal_key: str
    label: str
    weight: float
    status: EvidenceStatus
    risk_score: float | None = Field(default=None, ge=0.0, le=1.0)
    counts_toward_coverage: bool = False
    included_in_risk_denominator: bool = False
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    """Dual-axis Risk & Coverage summary produced by deterministic Python rules."""

    risk_score: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_band: RiskBand
    coverage_score: float = Field(ge=0.0, le=1.0)
    coverage_band: CoverageBand
    hard_rule_triggered: str | None = None
    manual_review_required: bool = False
    signals: list[SignalAssessment] = Field(default_factory=list)
    rules_version: str


class ExplanationBullet(BaseModel):
    """Single claim bullet in the user-facing explanation with mandatory citations."""

    text: str
    cited_edge_ids: list[str] = Field(default_factory=list)


class ExplanationResult(BaseModel):
    """Validated explanation payload (Bedrock LLM or deterministic Python fallback)."""

    mode: Literal["bedrock_validated", "deterministic_fallback"]
    validation_passed: bool
    validation_errors: list[str] = Field(default_factory=list)
    summary_banner: str
    bullets: list[ExplanationBullet] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    limitation_statement: str = (
        "WinterGuard assesses public evidence and collection linkage only—it does not verify "
        "bank-registered KYC without an authorised PSP integration, process payments, or guarantee "
        "that a person/organisation is fraudulent or how donated funds are spent."
    )


class InvestigationReport(BaseModel):
    """Complete persisted investigation output."""

    investigation_id: str
    created_at: datetime
    updated_at: datetime
    schema_version: str
    rules_version: str
    claim: ParsedUpiClaim
    fundraiser_classification: FundraiserClassification | None = None
    collector_outcomes: list[CollectorOutcome] = Field(default_factory=list)
    evidence_records: list[EvidenceRecord] = Field(default_factory=list)
    graph: EvidenceGraphPayload
    risk: RiskAssessment
    explanation: ExplanationResult
    metadata: dict[str, Any] = Field(default_factory=dict)
