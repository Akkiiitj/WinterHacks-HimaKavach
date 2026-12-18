from datetime import datetime, timezone
import time

from app.collectors.registries.manual_review import collect_manual_review_notes
from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records
from app.collectors.registries.public_reg_extractor import extract_public_governance_and_campaign
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import FundraiserClassification, ParsedUpiClaim
from app.providers.tavily_provider import SearchHit, TavilyProvider


async def run_darpan_lookup(
    claim: ParsedUpiClaim,
    darpan_hits: list[SearchHit],
    tavily: TavilyProvider,
    candidate_domains: list[str] | None = None,
    classification: FundraiserClassification | None = None,
) -> tuple[EvidenceStatus, list[EvidenceRecord], str | None]:
    """Run NGO Darpan lookup or cleanly mark not_applicable for informal/individual fundraisers."""
    now = datetime.now(timezone.utc)
    if (
        classification is not None
        and classification.fundraiser_type in {"informal_community_group", "individual_fundraiser", "event_based_fundraiser"}
        and not classification.claims_formal_registration
        and not darpan_hits
    ):
        return (
            EvidenceStatus.NOT_APPLICABLE,
            [
                EvidenceRecord(
                    evidence_id="ev_darpan_not_applicable",
                    collector="ngodarpan_web_adapter",
                    signal_key="governance",
                    status=EvidenceStatus.NOT_APPLICABLE,
                    excerpt=(
                        f"NGO Darpan check is not applicable for '{classification.fundraiser_type}' "
                        "without formal NGO registration claims."
                    ),
                    retrieved_at=now,
                    confidence=1.0,
                )
            ],
            None,
        )

    return await fetch_darpan_web_records(
        claim.pn,
        darpan_hits,
        tavily,
        candidate_domains=candidate_domains,
        classification=classification,
    )


def aggregate_registry_outcome(
    claim: ParsedUpiClaim,
    darpan_status: EvidenceStatus,
    darpan_records: list[EvidenceRecord],
    darpan_err: str | None,
    darpan_duration_ms: float,
    all_discovery_hits: list[SearchHit],
    crosslink_records: list[EvidenceRecord],
    candidate_domains: list[str] | None = None,
) -> tuple[CollectorOutcome, list[EvidenceRecord]]:
    """Combine parallel Darpan results with deterministic public registration & social corroboration."""
    t0 = time.perf_counter()
    pub_gov_records, campaign_records = extract_public_governance_and_campaign(
        all_discovery_hits, crosslink_records, claim.pa, candidate_domains=candidate_domains
    )
    manual_records = collect_manual_review_notes(claim)

    all_gov = darpan_records + pub_gov_records + manual_records
    if darpan_status == EvidenceStatus.OBSERVED:
        overall = EvidenceStatus.OBSERVED
    elif darpan_status == EvidenceStatus.UNAVAILABLE:
        overall = EvidenceStatus.UNAVAILABLE
    elif pub_gov_records:
        overall = EvidenceStatus.MANUAL_REVIEW
    elif darpan_status == EvidenceStatus.NOT_APPLICABLE:
        overall = EvidenceStatus.NOT_APPLICABLE
    elif darpan_status == EvidenceStatus.NOT_FOUND:
        overall = EvidenceStatus.NOT_FOUND
    else:
        overall = EvidenceStatus.MISSING

    outcome = CollectorOutcome(
        collector="registry_adapter",
        status=overall,
        duration_ms=round(darpan_duration_ms + (time.perf_counter() - t0) * 1000, 2),
        source_count=sum(1 for r in all_gov if r.status == EvidenceStatus.OBSERVED),
        error=darpan_err,
        records=all_gov,
    )
    return outcome, campaign_records


async def collect_registry_evidence(
    claim: ParsedUpiClaim,
    darpan_hits: list[SearchHit],
    all_discovery_hits: list[SearchHit],
    crosslink_records: list[EvidenceRecord],
    tavily: TavilyProvider,
    candidate_domains: list[str] | None = None,
    classification: FundraiserClassification | None = None,
) -> tuple[CollectorOutcome, list[EvidenceRecord]]:
    """Backward-compatible sequential wrapper around Darpan + public extraction."""
    t0 = time.perf_counter()
    darpan_status, darpan_records, darpan_err = await run_darpan_lookup(
        claim=claim,
        darpan_hits=darpan_hits,
        tavily=tavily,
        candidate_domains=candidate_domains,
        classification=classification,
    )
    return aggregate_registry_outcome(
        claim=claim,
        darpan_status=darpan_status,
        darpan_records=darpan_records,
        darpan_err=darpan_err,
        darpan_duration_ms=(time.perf_counter() - t0) * 1000,
        all_discovery_hits=all_discovery_hits,
        crosslink_records=crosslink_records,
        candidate_domains=candidate_domains,
    )
