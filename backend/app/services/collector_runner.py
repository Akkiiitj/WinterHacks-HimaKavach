import asyncio
from datetime import datetime, timezone
import time

from app.collectors.adverse_search import collect_adverse_search
from app.collectors.domain_intel import collect_domain_intel
from app.collectors.psp_adapter import PspAdapter
from app.collectors.registry_adapter import aggregate_registry_outcome, run_darpan_lookup
from app.collectors.web_crosslink import collect_web_crosslink
from app.config.settings import Settings
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import FundraiserClassification, ParsedUpiClaim
from app.providers.tavily_provider import TavilyProvider
from app.services.cache_manager import CacheManager
from app.services.discovery import DiscoveryResult

COLLECTOR_SIGNAL_MAP = {
    "domain_intel": "web_domain",
    "web_crosslink": "payment_consistency",
    "adverse_search": "adverse_media",
    "psp_adapter": "psp_bank_kyc",
    "registry_adapter": "governance",
}


async def _run_bounded(name: str, coro, timeout: float, semaphore: asyncio.Semaphore) -> CollectorOutcome:
    t0 = time.perf_counter()
    sig_key = COLLECTOR_SIGNAL_MAP.get(name, name)
    async with semaphore:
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


async def _cached_domain_intel(
    domains: list[str],
    settings: Settings,
    cache: CacheManager | None,
) -> CollectorOutcome:
    if not domains or cache is None:
        return await collect_domain_intel(domains, settings)

    key = f"domain:{domains[0].lower().strip()}"
    entry, is_expired = cache.get(key)
    if entry and not is_expired:
        out = CollectorOutcome.model_validate(entry.payload)
        for rec in out.records:
            rec.metadata["cached"] = True
            rec.metadata["original_retrieved_at"] = entry.original_retrieved_at.isoformat()
            if rec.excerpt and "[Cached" not in rec.excerpt:
                rec.excerpt = f"[Cached {entry.original_retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}] {rec.excerpt}"
        out.duration_ms = 1.0
        return out

    fresh = await collect_domain_intel(domains, settings)
    if fresh.status == EvidenceStatus.OBSERVED:
        cache.set(
            cache_key=key,
            evidence_type="domain_intel",
            source=f"domain:{domains[0]}",
            original_retrieved_at=datetime.now(timezone.utc),
            status=fresh.status.value,
            evidence_id=fresh.records[0].evidence_id if fresh.records else "ev_domain",
            payload=fresh.model_dump(mode="json"),
        )
    elif entry and fresh.status == EvidenceStatus.UNAVAILABLE:
        # Preserve live UNAVAILABLE status while attaching stale reference context cleanly
        for rec in fresh.records:
            rec.metadata["stale_cache_available"] = True
            rec.metadata["stale_cache_retrieved_at"] = entry.original_retrieved_at.isoformat()
    return fresh


async def _cached_web_crosslink(
    domains: list[str],
    claimed_vpa: str,
    settings: Settings,
    tavily: TavilyProvider,
    cache: CacheManager | None,
) -> CollectorOutcome:
    if not domains or cache is None:
        return await collect_web_crosslink(domains, claimed_vpa, settings, tavily=tavily)

    key = f"crosslink:{domains[0].lower().strip()}:{claimed_vpa.lower().strip()}"
    entry, is_expired = cache.get(key)
    if entry and not is_expired:
        out = CollectorOutcome.model_validate(entry.payload)
        for rec in out.records:
            rec.metadata["cached"] = True
            rec.metadata["original_retrieved_at"] = entry.original_retrieved_at.isoformat()
        out.duration_ms = 1.0
        return out

    fresh = await collect_web_crosslink(domains, claimed_vpa, settings, tavily=tavily)
    if fresh.status == EvidenceStatus.OBSERVED:
        cache.set(
            cache_key=key,
            evidence_type="web_crosslink",
            source=f"crosslink:{domains[0]}",
            original_retrieved_at=datetime.now(timezone.utc),
            status=fresh.status.value,
            evidence_id="ev_crosslink_summary",
            payload=fresh.model_dump(mode="json"),
        )
    return fresh


async def _timed_darpan(
    claim: ParsedUpiClaim,
    discovery: DiscoveryResult,
    tavily: TavilyProvider,
    classification: FundraiserClassification | None,
    cache: CacheManager | None,
    semaphore: asyncio.Semaphore,
    timeout: float,
) -> tuple[EvidenceStatus, list[EvidenceRecord], str | None, float]:
    t0 = time.perf_counter()
    is_not_applicable_informal = bool(
        classification
        and classification.fundraiser_type
        in {"informal_community_group", "individual_fundraiser", "event_based_fundraiser"}
        and not classification.claims_formal_registration
        and not discovery.darpan_hits
    )
    if is_not_applicable_informal:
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
                    retrieved_at=datetime.now(timezone.utc),
                    confidence=1.0,
                )
            ],
            None,
            0.0,
        )

    cache_key = f"darpan_v2:{(claim.pn or '').lower().strip()}:{','.join(discovery.candidate_domains[:1])}"
    if cache is not None and claim.pn:
        entry, is_expired = cache.get(cache_key)
        if entry and not is_expired:
            recs = [EvidenceRecord.model_validate(r) for r in entry.payload.get("records", [])]
            cached_prefix = f"[Cached {entry.original_retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}]"
            for rec in recs:
                rec.metadata["cached"] = True
                rec.metadata["original_retrieved_at"] = entry.original_retrieved_at.isoformat()
                if rec.excerpt and "[Cached" not in rec.excerpt:
                    rec.excerpt = f"{cached_prefix} {rec.excerpt}"
            return EvidenceStatus(entry.status), recs, None, 1.0

    async with semaphore:
        try:
            st, recs, err = await asyncio.wait_for(
                run_darpan_lookup(
                    claim=claim,
                    darpan_hits=discovery.darpan_hits,
                    tavily=tavily,
                    candidate_domains=discovery.candidate_domains,
                    classification=classification,
                ),
                timeout=timeout,
            )
            dur = (time.perf_counter() - t0) * 1000
            if (
                cache is not None
                and st in {EvidenceStatus.OBSERVED, EvidenceStatus.NOT_FOUND, EvidenceStatus.MANUAL_REVIEW}
                and claim.pn
            ):
                cache.set(
                    cache_key=cache_key,
                    evidence_type="registry_darpan",
                    source="ngodarpan.gov.in",
                    original_retrieved_at=datetime.now(timezone.utc),
                    status=st.value,
                    evidence_id=recs[0].evidence_id if recs else "ev_darpan",
                    payload={"records": [r.model_dump(mode="json") for r in recs]},
                )
            return st, recs, err, dur
        except asyncio.TimeoutError:
            dur = (time.perf_counter() - t0) * 1000
            return (
                EvidenceStatus.UNAVAILABLE,
                [
                    EvidenceRecord(
                        evidence_id="ev_darpan_timeout",
                        collector="ngodarpan_web_adapter",
                        signal_key="governance",
                        status=EvidenceStatus.UNAVAILABLE,
                        excerpt=f"Darpan search timed out after {timeout}s.",
                        retrieved_at=datetime.now(timezone.utc),
                    )
                ],
                "Darpan search timeout",
                dur,
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000
            return (
                EvidenceStatus.UNAVAILABLE,
                [
                    EvidenceRecord(
                        evidence_id="ev_darpan_error",
                        collector="ngodarpan_web_adapter",
                        signal_key="governance",
                        status=EvidenceStatus.UNAVAILABLE,
                        excerpt=f"Darpan search failed safely ({type(exc).__name__}).",
                        retrieved_at=datetime.now(timezone.utc),
                    )
                ],
                str(exc),
                dur,
            )


async def run_all_collectors(
    claim: ParsedUpiClaim,
    discovery: DiscoveryResult,
    settings: Settings,
    tavily: TavilyProvider,
    psp_adapter: PspAdapter,
    classification: FundraiserClassification | None = None,
    cache: CacheManager | None = None,
) -> tuple[list[CollectorOutcome], list[EvidenceRecord]]:
    """Run independent bounded collectors concurrently (max 5 via Semaphore) including Darpan."""
    timeout = settings.collector_timeout_seconds + 2.0
    semaphore = asyncio.Semaphore(5)

    domain_task = _run_bounded(
        "domain_intel",
        _cached_domain_intel(discovery.candidate_domains, settings, cache),
        timeout=timeout + 2.0,
        semaphore=semaphore,
    )
    crosslink_task = _run_bounded(
        "web_crosslink",
        _cached_web_crosslink(discovery.candidate_domains, claim.pa, settings, tavily, cache),
        timeout=timeout + 7.0,
        semaphore=semaphore,
    )
    adverse_task = _run_bounded(
        "adverse_search",
        collect_adverse_search(claim, tavily, excluded_domains=discovery.candidate_domains),
        timeout=timeout,
        semaphore=semaphore,
    )
    psp_task = _run_bounded(
        "psp_adapter",
        psp_adapter.lookup_vpa(claim.pa),
        timeout=timeout,
        semaphore=semaphore,
    )
    darpan_task = _timed_darpan(
        claim=claim,
        discovery=discovery,
        tavily=tavily,
        classification=classification,
        cache=cache,
        semaphore=semaphore,
        timeout=timeout,
    )

    domain_out, crosslink_out, adverse_out, psp_out, darpan_res = await asyncio.gather(
        domain_task, crosslink_task, adverse_task, psp_task, darpan_task, return_exceptions=False
    )

    darpan_status, darpan_records, darpan_err, darpan_ms = darpan_res
    registry_out, campaign_records = aggregate_registry_outcome(
        claim=claim,
        darpan_status=darpan_status,
        darpan_records=darpan_records,
        darpan_err=darpan_err,
        darpan_duration_ms=darpan_ms,
        all_discovery_hits=discovery.all_hits,
        crosslink_records=crosslink_out.records,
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
