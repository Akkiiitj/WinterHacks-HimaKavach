import asyncio
from datetime import datetime, timezone
import time

from app.collectors.adverse_search import collect_adverse_search
from app.collectors.domain_intel import collect_domain_intel
from app.collectors.psp_adapter import PspAdapter
from app.collectors.registry_adapter import collect_registry_evidence
from app.collectors.web_crosslink import collect_web_crosslink
from app.config.settings import Settings
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import ParsedUpiClaim
from app.providers.tavily_provider import TavilyProvider
from app.services.discovery import DiscoveryResult


COLLECTOR_SIGNAL_MAP = {
    "domain_intel": "web_domain",
    "web_crosslink": "payment_consistency",
    "adverse_search": "adverse_media",
    "psp_adapter": "psp_bank_kyc",
    "registry_adapter": "governance",
}


async def _run_bounded(name: str, coro, timeout: float) -> CollectorOutcome:
    t0 = time.perf_counter()
    sig_key = COLLECTOR_SIGNAL_MAP.get(name, name)
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        return CollectorOutcome(
            collector=name,
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=f"Collector '{name}' timed out after {timeout}s.",
            records=[
                EvidenceRecord(
                    evidence_id=f"ev_{name}_timeout",
                    collector=name,
                    signal_key=sig_key,
                    status=EvidenceStatus.UNAVAILABLE,
                    excerpt=f"Collector '{name}' timed out after {timeout}s.",
                    retrieved_at=datetime.now(timezone.utc),
                )
            ],
        )
    except Exception as exc:
        return CollectorOutcome(
            collector=name,
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=f"{type(exc).__name__}: {exc}",
            records=[
                EvidenceRecord(
                    evidence_id=f"ev_{name}_error",
                    collector=name,
                    signal_key=sig_key,
                    status=EvidenceStatus.UNAVAILABLE,
                    excerpt=f"Collector '{name}' failed safely ({type(exc).__name__}).",
                    retrieved_at=datetime.now(timezone.utc),
                )
            ],
        )


async def run_all_collectors(
    claim: ParsedUpiClaim,
    discovery: DiscoveryResult,
    settings: Settings,
    tavily: TavilyProvider,
    psp_adapter: PspAdapter,
) -> tuple[list[CollectorOutcome], list[EvidenceRecord]]:
    """Run independent bounded collectors concurrently and aggregate evidence records."""
    timeout = settings.collector_timeout_seconds + 2.0

    domain_task = _run_bounded(
        "domain_intel",
        collect_domain_intel(discovery.candidate_domains, settings),
        timeout=timeout + 2.0,
    )
    crosslink_task = _run_bounded(
        "web_crosslink",
        collect_web_crosslink(discovery.candidate_domains, claim.pa, settings, tavily=tavily),
        timeout=timeout + 7.0,
    )
    adverse_task = _run_bounded(
        "adverse_search",
        collect_adverse_search(claim, tavily),
        timeout=timeout,
    )
    psp_task = _run_bounded(
        "psp_adapter",
        psp_adapter.lookup_vpa(claim.pa),
        timeout=timeout,
    )

    domain_out, crosslink_out, adverse_out, psp_out = await asyncio.gather(
        domain_task, crosslink_task, adverse_task, psp_task
    )

    registry_out, campaign_records = await collect_registry_evidence(
        claim=claim,
        darpan_hits=discovery.darpan_hits,
        all_discovery_hits=discovery.all_hits,
        crosslink_records=crosslink_out.records,
        tavily=tavily,
        candidate_domains=discovery.candidate_domains,
    )

    outcomes = [domain_out, crosslink_out, adverse_out, registry_out, psp_out]
    all_records: list[EvidenceRecord] = []
    for out in outcomes:
        all_records.extend(out.records)

    if discovery.status == EvidenceStatus.UNAVAILABLE:
        all_records.append(
            EvidenceRecord(
                evidence_id="ev_discovery_unavail",
                collector="discovery",
                signal_key="campaign_proof",
                status=EvidenceStatus.UNAVAILABLE,
                excerpt=f"Web discovery unavailable: {discovery.error}",
                retrieved_at=discovery.retrieved_at,
            )
        )
    elif not campaign_records:
        all_records.append(
            EvidenceRecord(
                evidence_id="ev_campaign_not_found",
                collector="discovery",
                signal_key="campaign_proof",
                status=EvidenceStatus.NOT_FOUND,
                excerpt="Web discovery completed; no public campaign posts or impact history found.",
                retrieved_at=discovery.retrieved_at,
                confidence=0.8,
            )
        )
    else:
        all_records.extend(campaign_records)

    return outcomes, all_records
