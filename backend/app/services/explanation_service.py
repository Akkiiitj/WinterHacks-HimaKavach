import json

from app.models.evidence import CollectorOutcome, EvidenceRecord
from app.models.graph import EvidenceGraphPayload
from app.models.investigation import (
    ExplanationBullet,
    ExplanationResult,
    ParsedUpiClaim,
    RiskAssessment,
)
from app.providers.bedrock_claude_provider import BedrockClaudeProvider
from app.services.explanation_validator import validate_explanation_draft

BANNER_LABELS = {
    "lower_observed_risk": "Lower Observed Risk — Public Linkage Supported",
    "caution": "Caution — Partial Linkage / Manual Verification Needed",
    "high_risk": "High Risk — Contradiction or Strong Warning Detected",
    "insufficient_evidence": "Insufficient Evidence — Verify Directly Before Donating",
}


def build_deterministic_explanation(
    claim: ParsedUpiClaim,
    graph: EvidenceGraphPayload,
    risk: RiskAssessment,
    validation_errors: list[str] | None = None,
) -> ExplanationResult:
    """Deterministic Python explanation grounded strictly in graph edges and computed scores."""
    banner = f"{BANNER_LABELS[risk.risk_band]} (Coverage: {round(risk.coverage_score * 100)}%)"

    # Prioritise contradictory / manual_review / observed / unavailable edges
    priority_order = {"contradictory": 0, "manual_review": 1, "observed": 2, "inferred": 3, "not_found": 4, "unavailable": 5, "missing": 6}
    sorted_edges = sorted(graph.edges, key=lambda e: priority_order.get(e.status, 9))

    bullets: list[ExplanationBullet] = []
    for edge in sorted_edges[:5]:
        text = edge.excerpt or f"{edge.relation} check reported status '{edge.status}'."
        if edge.status == "unavailable":
            text = f"[{edge.collector} unavailable] {text}"
        elif edge.status == "not_found":
            text = f"[Not found] {text}"
        bullets.append(ExplanationBullet(text=f"{text} [{edge.edge_id}]", cited_edge_ids=[edge.edge_id]))

    if not bullets and graph.edges:
        first = graph.edges[0]
        bullets.append(
            ExplanationBullet(
                text=f"QR payment claim parsed for '{claim.pa}' [{first.edge_id}].",
                cited_edge_ids=[first.edge_id],
            )
        )

    next_steps = [
        f"Check the bank-registered recipient name shown in your UPI app before entering your PIN for '{claim.pa}'.",
        "Contact the organisation using a phone number or website found independently (not solely from the forwarded message).",
    ]
    if risk.hard_rule_triggered == "HR-1_VERIFIED_DOMAIN_VPA_CONTRADICTION":
        next_steps.insert(0, "Do not pay this QR until the official website's discrepancy with the VPA is resolved.")
    elif risk.coverage_band == "insufficient_evidence":
        next_steps.insert(0, "Public records are sparse or unavailable—ask the organiser directly for verifiable receipts or registration proof.")

    return ExplanationResult(
        mode="deterministic_fallback",
        validation_passed=True,
        validation_errors=validation_errors or [],
        summary_banner=banner,
        bullets=bullets,
        next_steps=next_steps,
    )


def generate_validated_explanation(
    bedrock: BedrockClaudeProvider,
    claim: ParsedUpiClaim,
    outcomes: list[CollectorOutcome],
    records: list[EvidenceRecord],
    graph: EvidenceGraphPayload,
    risk: RiskAssessment,
) -> ExplanationResult:
    """Attempt Bedrock explanation; enforce Pydantic + semantic grounding; fall back deterministically."""
    if not bedrock.settings.enable_bedrock_explainer:
        return build_deterministic_explanation(claim, graph, risk)

    context_payload = {
        "claim": claim.model_dump(mode="json"),
        "risk": risk.model_dump(mode="json"),
        "collector_statuses": [{"collector": o.collector, "status": o.status.value, "error": o.error} for o in outcomes],
        "graph": graph.model_dump(mode="json"),
    }
    allowed_text = json.dumps(
        {
            "claim": claim.model_dump(mode="json"),
            "records": [r.model_dump(mode="json") for r in records],
            "edges": [e.model_dump(mode="json") for e in graph.edges],
        },
        ensure_ascii=False,
    )

    draft_dict = bedrock.generate_grounded_explanation(context_payload)
    if not draft_dict:
        return build_deterministic_explanation(
            claim,
            graph,
            risk,
            validation_errors=["Bedrock explainer returned no response; used deterministic fallback."],
        )

    validated, errors = validate_explanation_draft(draft_dict, graph, risk, allowed_text)
    if validated is None:
        return build_deterministic_explanation(claim, graph, risk, validation_errors=errors)

    return ExplanationResult(
        mode="bedrock_validated",
        validation_passed=True,
        validation_errors=[],
        summary_banner=validated.summary_banner,
        bullets=validated.bullets,
        next_steps=validated.next_steps
        or [
            f"Verify the recipient name displayed by your UPI app before confirming payment to '{claim.pa}'.",
        ],
    )
