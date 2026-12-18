from datetime import datetime, timezone
import re
from app.config.risk_rules import GENERIC_NON_DISTINCTIVE_WORDS, IDENTITY_HIGH_MATCH_THRESHOLD
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.providers.tavily_provider import SearchHit, TavilyProvider
from app.services.identity_matcher import (
    normalize_for_comparison,
    score_candidate_match,
    segment_compound_word,
)

DARPAN_ID_RE = re.compile(r"\b([A-Z]{2}/\d{4}/\d{5,8})\b")
TRUSTEE_HINT_RE = re.compile(
    r"(?:president|secretary|treasurer|chairman|chief functionary|trustee)\s*[:\-–]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})",
    re.IGNORECASE,
)


def _clean_search_name(name: str) -> str:
    return re.sub(r"%(?![0-9A-Fa-f]{2})", " ", name).strip()


def _darpan_hit_matches_org(org_name: str, hit_title: str, hit_snippet: str) -> bool:
    cleaned = _clean_search_name(org_name)
    org_tokens = [t for t in normalize_for_comparison(cleaned).split() if len(t) > 2]
    if not org_tokens:
        return False
    combined_text = f"{hit_title} {hit_snippet}"
    combined_norm = normalize_for_comparison(combined_text, strip_suffixes=False)
    combined_tokens = set(combined_norm.split())
    overlap = sum(1 for t in org_tokens if t in combined_tokens)
    if overlap >= max(1, min(2, len(org_tokens))):
        return True

    # Support concatenated/misspelled org names (e.g., 'AadaranaHome', 'AARDANAPAYMENT')
    if len(org_tokens) == 1 and len(org_tokens[0]) >= 6:
        segs = [
            s for s in segment_compound_word(org_tokens[0])
            if len(s) >= 4 and s not in GENERIC_NON_DISTINCTIVE_WORDS
        ]
        if any(s in combined_tokens for s in segs):
            return True

    title_tokens = [
        t for t in normalize_for_comparison(hit_title, strip_suffixes=True).split()
        if len(t) >= 4 and t not in GENERIC_NON_DISTINCTIVE_WORDS
    ]
    for t in title_tokens:
        threshold = 0.76 if len(t) >= 5 else IDENTITY_HIGH_MATCH_THRESHOLD
        if score_candidate_match(t, cleaned).similarity >= threshold:
            return True
    return score_candidate_match(cleaned, hit_title).similarity >= IDENTITY_HIGH_MATCH_THRESHOLD


def _extract_domain_root(candidate_domains: list[str] | None) -> str | None:
    if not candidate_domains:
        return None
    host = candidate_domains[0].lower().strip()
    if host.startswith("www."):
        host = host[4:]
    root = host.split(".", 1)[0]
    root_clean = re.sub(r"[^a-z0-9]+", " ", root).strip()
    return root_clean if len(root_clean) >= 3 else None


def _filter_darpan_hits(hits: list[SearchHit], match_name: str) -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    for idx, hit in enumerate(hits):
        url_lower = hit.url.lower()
        if "ngodarpan.gov.in" not in hit.domain:
            continue
        # Exclude static circulars/PDF resources hosted on ngodarpan.gov.in (e.g., RBI PDFs)
        if url_lower.endswith(".pdf") or "/rss/" in url_lower or "/rsrc/" in url_lower:
            continue
        if not _darpan_hit_matches_org(match_name, hit.title, hit.snippet):
            continue
        combined = f"{hit.title} {hit.snippet}"
        darpan_ids = DARPAN_ID_RE.findall(combined)
        office_bearers = [m.strip() for m in TRUSTEE_HINT_RE.findall(combined)]
        records.append(
            EvidenceRecord(
                evidence_id=f"ev_darpan_{idx}",
                collector="ngodarpan_web_adapter",
                signal_key="governance",
                status=EvidenceStatus.OBSERVED,
                source_url=hit.url,
                excerpt=f"Public NGO Darpan index hit: {hit.title} — {hit.snippet[:200]}",
                retrieved_at=hit.retrieved_at,
                confidence=0.9 if darpan_ids else 0.78,
                metadata={
                    "registry_type": "darpan",
                    "darpan_ids": darpan_ids,
                    "office_bearers": office_bearers,
                    "title": hit.title,
                },
            )
        )
    return records


async def fetch_darpan_web_records(
    org_name: str | None,
    existing_darpan_hits: list[SearchHit],
    tavily: TavilyProvider,
    candidate_domains: list[str] | None = None,
) -> tuple[EvidenceStatus, list[EvidenceRecord], str | None]:
    """Query accessible public ngodarpan.gov.in search results via Tavily (no portal scraping/CAPTCHA bypass)."""
    now = datetime.now(timezone.utc)
    if not org_name:
        return (
            EvidenceStatus.MISSING,
            [
                EvidenceRecord(
                    evidence_id="ev_darpan_missing_name",
                    collector="ngodarpan_web_adapter",
                    signal_key="governance",
                    status=EvidenceStatus.MISSING,
                    excerpt="No organisation name claimed in QR; Darpan lookup skipped.",
                    retrieved_at=now,
                )
            ],
            None,
        )

    clean_name = _clean_search_name(org_name)
    hits = list(existing_darpan_hits)
    searched_primary = False
    if not hits:
        searched_primary = True
        batch = await tavily.search(f'site:ngodarpan.gov.in "{clean_name}"', max_results=5)
        if batch.status == EvidenceStatus.UNAVAILABLE:
            return (
                EvidenceStatus.UNAVAILABLE,
                [
                    EvidenceRecord(
                        evidence_id="ev_darpan_unavail",
                        collector="ngodarpan_web_adapter",
                        signal_key="governance",
                        status=EvidenceStatus.UNAVAILABLE,
                        source_url="https://ngodarpan.gov.in",
                        excerpt=f"NGO Darpan public search unavailable: {batch.error}",
                        retrieved_at=now,
                    )
                ],
                batch.error,
            )
        hits = batch.hits

    records = _filter_darpan_hits(hits, org_name)

    # Fallback: when claimed pn has no spaces (e.g. "AadaranaHome"), search the clean domain root ("aadarana")
    if not records and " " not in clean_name and hasattr(tavily, "search"):
        domain_root = _extract_domain_root(candidate_domains)
        already_searched_same = searched_primary and domain_root and domain_root.lower() == clean_name.lower()
        if domain_root and not already_searched_same:
            fallback_batch = await tavily.search(f'site:ngodarpan.gov.in "{domain_root}"', max_results=5)
            if fallback_batch.status != EvidenceStatus.UNAVAILABLE:
                records = _filter_darpan_hits(fallback_batch.hits, domain_root)

    if not records:
        return (
            EvidenceStatus.NOT_FOUND,
            [
                EvidenceRecord(
                    evidence_id="ev_darpan_not_found",
                    collector="ngodarpan_web_adapter",
                    signal_key="governance",
                    status=EvidenceStatus.NOT_FOUND,
                    source_url="https://ngodarpan.gov.in",
                    excerpt=f"Searched public NGO Darpan index for '{org_name}'; no matching listing found.",
                    retrieved_at=now,
                    confidence=0.8,
                )
            ],
            None,
        )

    return EvidenceStatus.OBSERVED, records, None
