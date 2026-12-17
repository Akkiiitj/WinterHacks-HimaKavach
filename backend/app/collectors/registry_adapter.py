from datetime import datetime, timezone
import time

from app.collectors.registries.manual_review import collect_manual_review_notes
from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records
from app.collectors.registries.public_reg_extractor import extract_public_governance_and_campaign
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import ParsedUpiClaim
from app.providers.tavily_provider import SearchHit, TavilyProvider


async def collect_registry_evidence(
    claim: ParsedUpiClaim,
    darpan_hits: list[SearchHit],
    all_discovery_hits: list[SearchHit],
    crosslink_records: list[EvidenceRecord],
    tavily: TavilyProvider,
    candidate_domains: list[str] | None = None,
) -> tuple[CollectorOutcome, list[EvidenceRecord]]:
    """Dispatch V1 active registry adapters cleanly without bypassing portal access controls."""
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    darpan_status, darpan_records, darpan_err = await fetch_darpan_web_records(
        claim.pn, darpan_hits, tavily, candidate_domains=candidate_domains
    )
    pub_gov_records, campaign_records = extract_public_governance_and_campaign(
        all_discovery_hits, crosslink_records, claim.pa
    )
    manual_records = collect_manual_review_notes(claim)

    all_gov = darpan_records + pub_gov_records + manual_records
    if darpan_status == EvidenceStatus.OBSERVED:
        overall = EvidenceStatus.OBSERVED
    elif darpan_status == EvidenceStatus.UNAVAILABLE:
        overall = EvidenceStatus.UNAVAILABLE
    elif pub_gov_records:
        overall = EvidenceStatus.MANUAL_REVIEW
    elif darpan_status == EvidenceStatus.NOT_FOUND:
        overall = EvidenceStatus.NOT_FOUND
    else:
        overall = EvidenceStatus.MISSING

    outcome = CollectorOutcome(
        collector="registry_adapter",
        status=overall,
        duration_ms=round((time.perf_counter() - t0) * 1000, 2),
        source_count=sum(1 for r in all_gov if r.status == EvidenceStatus.OBSERVED),
        error=darpan_err,
        records=all_gov,
    )
    return outcome, campaign_records
