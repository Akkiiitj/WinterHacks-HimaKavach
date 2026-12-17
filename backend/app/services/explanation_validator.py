import re
from pydantic import BaseModel, Field

from app.models.graph import EvidenceGraphPayload
from app.models.investigation import ExplanationBullet, RiskAssessment

URL_RE = re.compile(r"https?://[^\s)\]>'\"]+", re.IGNORECASE)
DARPAN_ID_RE = re.compile(r"\b[A-Z]{2}/\d{4}/\d{5,8}\b")

FORBIDDEN_ABSOLUTE_PHRASES = (
    "guaranteed safe",
    "100% safe",
    "verified legitimate charity",
    "definitely a scam",
    "proven fraud",
    "confirmed fraud",
    "unavailable check passed",
    "unavailable checks passed",
)


class LlmExplanationDraft(BaseModel):
    summary_banner: str = Field(min_length=5, max_length=220)
    bullets: list[ExplanationBullet] = Field(min_length=1, max_length=6)
    next_steps: list[str] = Field(default_factory=list, max_length=5)


def validate_explanation_draft(
    raw_draft: dict,
    graph: EvidenceGraphPayload,
    risk: RiskAssessment,
    allowed_source_text: str,
) -> tuple[LlmExplanationDraft | None, list[str]]:
    """Enforce Pydantic schema + semantic grounding checks against real graph edges and Python scores."""
    errors: list[str] = []
    try:
        draft = LlmExplanationDraft.model_validate(raw_draft)
    except Exception as exc:
        return None, [f"Schema validation failed: {exc}"]

    valid_edge_ids = {e.edge_id for e in graph.edges}
    unavailable_edge_ids = {e.edge_id for e in graph.edges if e.status == "unavailable"}
    lower_source = allowed_source_text.lower()

    for idx, bullet in enumerate(draft.bullets):
        if not bullet.cited_edge_ids:
            errors.append(f"Bullet {idx + 1} lacks cited_edge_ids.")
        for eid in bullet.cited_edge_ids:
            if eid not in valid_edge_ids:
                errors.append(f"Bullet {idx + 1} cited non-existent edge_id '{eid}'.")
            elif eid in unavailable_edge_ids and any(
                clean_kw in bullet.text.lower() for clean_kw in ("clean", "passed", "verified safe", "confirmed")
            ):
                errors.append(f"Bullet {idx + 1} framed unavailable edge '{eid}' as clean/verified.")

        for url in URL_RE.findall(bullet.text):
            if url.lower().rstrip(".,") not in lower_source:
                errors.append(f"Bullet {idx + 1} introduced unsupported URL '{url}'.")

        for reg_id in DARPAN_ID_RE.findall(bullet.text):
            if reg_id not in allowed_source_text:
                errors.append(f"Bullet {idx + 1} introduced unsupported registration ID '{reg_id}'.")

    full_text_lower = " ".join([draft.summary_banner, *(b.text for b in draft.bullets)]).lower()
    for phrase in FORBIDDEN_ABSOLUTE_PHRASES:
        if phrase in full_text_lower:
            errors.append(f"Forbidden absolute claim detected: '{phrase}'.")

    if risk.risk_band == "high_risk" and any(w in draft.summary_banner.lower() for w in ("safe", "low risk", "verified chain")):
        errors.append("Summary banner contradicts Python high_risk verdict.")
    if risk.risk_band == "insufficient_evidence" and "insufficient" not in draft.summary_banner.lower():
        errors.append("Summary banner must preserve insufficient_evidence verdict.")

    if errors:
        return None, errors
    return draft, []
