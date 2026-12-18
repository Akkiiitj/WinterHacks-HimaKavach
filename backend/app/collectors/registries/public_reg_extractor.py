from datetime import datetime, timezone
import re
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.providers.tavily_provider import SearchHit

YEAR_RE = re.compile(r"\b(201\d|202[0-6])\b")
DARPAN_ID_RE = re.compile(r"(?:(?<![A-Za-z])|(?<=ID))([A-Z]{2}/\d{4}/\d{5,8})\b")
TAX_RE = re.compile(r"\b(80\s?G|12\s?A[AB]?|FCRA)\b", re.IGNORECASE)
COORDINATOR_RE = re.compile(
    r"(?:trustee|secretary|president|treasurer|founder|coordinator|organiser|organizer)\s*[:\-–]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})"
)
SOCIAL_PLATFORMS = ("instagram.com", "facebook.com", "fb.com", "x.com", "twitter.com", "youtube.com", "youtu.be", "linkedin.com")
CROWDFUND_HOSTS = ("ketto.org", "milaap.org", "giveindia.org")


def classify_source_independence(
    hit: SearchHit,
    candidate_domains: list[str] | None = None,
) -> tuple[str, str, str]:
    """Deterministically classify public reference independence, specificity, and reliability."""
    host = hit.domain.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    cand_set = {
        (d.lower().strip()[4:] if d.lower().strip().startswith("www.") else d.lower().strip())
        for d in (candidate_domains or [])
        if d and d.strip()
    }
    text = f"{hit.title} {hit.snippet}"

    if any(host == d or host.endswith(f".{d}") for d in cand_set):
        independence = "self_published"
    elif any(s in host for s in SOCIAL_PLATFORMS):
        independence = "associated"
    elif any(c in host for c in CROWDFUND_HOSTS) or "." in host:
        independence = "independent"
    else:
        independence = "unknown"

    has_year = bool(YEAR_RE.search(text))
    has_reg = bool(DARPAN_ID_RE.search(text) or TAX_RE.search(text))
    has_coord = bool(COORDINATOR_RE.search(text))

    if (has_year and has_coord) or has_reg:
        specificity = "specific"
    elif has_year or len(hit.snippet.strip()) >= 80:
        specificity = "descriptive"
    else:
        specificity = "generic"

    if independence == "independent" and specificity == "specific":
        reliability = "moderate"
    elif independence in {"independent", "associated"} and specificity in {"descriptive", "specific"}:
        reliability = "weak"
    else:
        reliability = "unassessed"

    return independence, specificity, reliability


def extract_public_governance_and_campaign(
    discovery_hits: list[SearchHit],
    crosslink_records: list[EvidenceRecord],
    claimed_vpa: str,
    candidate_domains: list[str] | None = None,
) -> tuple[list[EvidenceRecord], list[EvidenceRecord]]:
    """Deterministically extract public registration IDs, coordinators, and independent corroboration."""
    now = datetime.now(timezone.utc)
    gov_records: list[EvidenceRecord] = []
    campaign_records: list[EvidenceRecord] = []

    for rec in crosslink_records:
        d_ids = rec.metadata.get("darpan_ids") or []
        t_ids = rec.metadata.get("tax_mentions") or []
        if d_ids or t_ids:
            gov_records.append(
                EvidenceRecord(
                    evidence_id=f"ev_pubreg_{rec.evidence_id}",
                    collector="public_reg_extractor",
                    signal_key="governance",
                    status=EvidenceStatus.OBSERVED,
                    source_url=rec.source_url,
                    excerpt=f"Website mentions registration/tax identifiers: Darpan={d_ids or 'none'}, Tax={t_ids or 'none'}.",
                    retrieved_at=rec.retrieved_at,
                    confidence=0.7,
                    metadata={"darpan_ids": d_ids, "tax_mentions": t_ids, "self_published": True},
                )
            )

    observed_years: set[int] = set()
    coordinators: list[str] = []
    vpa_public_urls: list[str] = []
    independent_domains: set[str] = set()
    self_or_assoc_domains: set[str] = set()
    current_year = now.year

    for idx, hit in enumerate(discovery_hits):
        text = f"{hit.title} {hit.snippet}"
        years = [int(y) for y in YEAR_RE.findall(text)]
        observed_years.update(years)
        coords = COORDINATOR_RE.findall(text)
        for c in coords:
            if c not in coordinators:
                coordinators.append(c)
        if claimed_vpa.lower() in text.lower():
            vpa_public_urls.append(hit.url)

        independence, specificity, reliability = classify_source_independence(hit, candidate_domains)
        if independence == "independent" and specificity in {"descriptive", "specific"}:
            independent_domains.add(hit.domain)
        else:
            self_or_assoc_domains.add(hit.domain)

        d_ids = DARPAN_ID_RE.findall(text)
        t_ids = [t.upper().replace(" ", "") for t in TAX_RE.findall(text)]
        if d_ids or t_ids:
            gov_records.append(
                EvidenceRecord(
                    evidence_id=f"ev_search_reg_{idx}",
                    collector="public_reg_extractor",
                    signal_key="governance",
                    status=EvidenceStatus.OBSERVED,
                    source_url=hit.url,
                    excerpt=f"Public page mentions registration/tax terms ({d_ids or t_ids}): {hit.snippet[:180]}",
                    retrieved_at=hit.retrieved_at,
                    confidence=0.72,
                    metadata={
                        "darpan_ids": d_ids,
                        "tax_mentions": t_ids,
                        "source_independence": independence,
                        "specificity": specificity,
                        "reliability": reliability,
                    },
                )
            )

    if discovery_hits:
        has_multi_year = any(y <= current_year - 1 for y in observed_years)
        campaign_records.append(
            EvidenceRecord(
                evidence_id="ev_campaign_history",
                collector="public_reg_extractor",
                signal_key="campaign_proof",
                status=EvidenceStatus.OBSERVED,
                source_url=discovery_hits[0].url,
                excerpt=(
                    f"Public footprint across {len(discovery_hits)} source(s) "
                    f"({len(independent_domains)} independent domain(s)); "
                    f"years observed={sorted(observed_years) or 'undated'}, "
                    f"coordinators={coordinators[:4] or 'none'}, "
                    f"VPA public mentions={len(vpa_public_urls)}."
                ),
                retrieved_at=now,
                confidence=0.8 if (has_multi_year or independent_domains) else 0.6,
                metadata={
                    "hit_count": len(discovery_hits),
                    "independent_domain_count": len(independent_domains),
                    "independent_domains": sorted(independent_domains),
                    "self_or_associated_domains": sorted(self_or_assoc_domains),
                    "years_observed": sorted(observed_years),
                    "has_multi_year_history": has_multi_year,
                    "coordinators": coordinators[:8],
                    "vpa_public_urls": vpa_public_urls[:5],
                },
            )
        )

    return gov_records, campaign_records
