from datetime import datetime, timezone
import re
from app.collectors.registries.public_reg_extractor import classify_source_independence
from app.config.risk_rules import (
    GENERIC_NON_DISTINCTIVE_WORDS,
    IDENTITY_HIGH_MATCH_THRESHOLD,
    IDENTITY_MIN_COMPOUND_LEN,
)
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.models.investigation import FundraiserClassification
from app.providers.tavily_provider import SearchHit, TavilyProvider
from app.services.identity_matcher import (
    normalize_for_comparison,
    score_candidate_match,
    segment_compound_word,
)

DARPAN_ID_RE = re.compile(r"(?:(?<![A-Za-z])|(?<=ID))([A-Z]{2}/\d{4}/\d{5,8})\b")
TRUSTEE_HINT_RE = re.compile(
    r"(?:president|secretary|treasurer|chairman|chief functionary|trustee)\s*[:\-–]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})",
    re.IGNORECASE,
)
NON_NGO_DARPAN_TYPES = frozenset(
    {"informal_community_group", "individual_fundraiser", "event_based_fundraiser"}
)


def _is_darpan_not_applicable(classification: FundraiserClassification | None) -> bool:
    return bool(
        classification is not None
        and classification.fundraiser_type in NON_NGO_DARPAN_TYPES
        and not classification.claims_formal_registration
    )


def _clean_search_name(name: str) -> str:
    return re.sub(r"%(?![0-9A-Fa-f]{2})", " ", name).strip()


def _extract_domain_root(candidate_domains: list[str] | None) -> str | None:
    if not candidate_domains:
        return None
    host = candidate_domains[0].lower().strip()
    if host.startswith("www."):
        host = host[4:]
    root = host.split(".", 1)[0]
    root_clean = re.sub(r"[^a-z0-9]+", " ", root).strip()
    return root_clean if len(root_clean) >= 3 else None


def _extract_distinctive_org_tokens(org_name: str) -> tuple[list[str], bool]:
    """Return (distinctive_tokens, has_non_generic) using >=4 char & generic stop-list guards."""
    cleaned = _clean_search_name(org_name)
    norm_tokens = normalize_for_comparison(cleaned, strip_suffixes=True).split()
    expanded: list[str] = []
    for tok in norm_tokens:
        if len(tok) >= 6:
            segs = segment_compound_word(tok)
            expanded.extend(segs if segs else [tok])
        else:
            expanded.append(tok)

    non_generic = [
        t
        for t in expanded
        if len(t) >= IDENTITY_MIN_COMPOUND_LEN and t not in GENERIC_NON_DISTINCTIVE_WORDS
    ]
    if non_generic:
        return list(dict.fromkeys(non_generic)), True

    fallback = [t for t in expanded if len(t) >= IDENTITY_MIN_COMPOUND_LEN]
    return list(dict.fromkeys(fallback)), False


def _build_darpan_candidate_terms(
    org_name: str,
    candidate_domains: list[str] | None = None,
) -> list[str]:
    """Build clean search terms from segmented QR pn + domain root without quoting mashed bank strings."""
    cleaned = _clean_search_name(org_name)
    norm_raw = normalize_for_comparison(cleaned, strip_suffixes=False)
    raw_tokens = norm_raw.split()
    domain_root = _extract_domain_root(candidate_domains)

    candidates: list[str] = []
    has_long_concat = any(
        len(t) >= 14
        and t not in GENERIC_NON_DISTINCTIVE_WORDS
        and len(segment_compound_word(t)) > 1
        for t in raw_tokens
    )
    if len(raw_tokens) <= 1 or has_long_concat:
        distinct_tokens, has_non_generic = _extract_distinctive_org_tokens(cleaned)
        if has_non_generic and distinct_tokens:
            candidates.append(" ".join(distinct_tokens[:3]))
        if (
            domain_root
            and len(domain_root) >= IDENTITY_MIN_COMPOUND_LEN
            and domain_root not in GENERIC_NON_DISTINCTIVE_WORDS
        ):
            candidates.append(domain_root)
        if not candidates and distinct_tokens:
            candidates.append(" ".join(distinct_tokens[:3]))
        if not candidates and cleaned:
            candidates.append(cleaned)
    elif cleaned:
        candidates.append(cleaned)

    deduped: list[str] = []
    seen: set[str] = set()
    for term in candidates:
        key = term.lower().strip()
        if key and key not in seen:
            seen.add(key)
            deduped.append(term.strip())
    return deduped


def _darpan_hit_matches_org(org_name: str, hit_title: str, hit_snippet: str) -> bool:
    cleaned = _clean_search_name(org_name)
    distinct_tokens, has_non_generic = _extract_distinctive_org_tokens(cleaned)
    if not distinct_tokens:
        return False

    combined_text = f"{hit_title} {hit_snippet}"
    combined_norm = normalize_for_comparison(combined_text, strip_suffixes=False)
    combined_raw_tokens = combined_norm.split()
    combined_tokens: set[str] = set(combined_raw_tokens)
    for tok in combined_raw_tokens:
        if len(tok) >= 6:
            for seg in segment_compound_word(tok, extra_vocab=distinct_tokens):
                if len(seg) >= IDENTITY_MIN_COMPOUND_LEN and seg not in GENERIC_NON_DISTINCTIVE_WORDS:
                    combined_tokens.add(seg)

    # Purely generic org names (e.g., "Seva Trust" or "Winter Care") must match title strongly,
    # never on a single generic word inside a snippet.
    if not has_non_generic:
        title_tokens = set(normalize_for_comparison(hit_title, strip_suffixes=False).split())
        if len(distinct_tokens) >= 2 and all(t in title_tokens for t in distinct_tokens):
            return True
        return score_candidate_match(cleaned, hit_title).similarity >= IDENTITY_HIGH_MATCH_THRESHOLD

    overlap = sum(1 for t in distinct_tokens if t in combined_tokens)
    required = 1 if len(distinct_tokens) == 1 else min(2, len(distinct_tokens))
    if overlap >= required:
        return True

    if score_candidate_match(cleaned, hit_title).similarity >= IDENTITY_HIGH_MATCH_THRESHOLD:
        return True

    cand_distinct = [
        t
        for t in combined_tokens
        if len(t) >= IDENTITY_MIN_COMPOUND_LEN and t not in GENERIC_NON_DISTINCTIVE_WORDS
    ]
    for dtok in distinct_tokens:
        if score_candidate_match(dtok, combined_text).similarity >= IDENTITY_HIGH_MATCH_THRESHOLD:
            return True
        for ctok in cand_distinct:
            threshold = 0.76 if (len(dtok) >= 5 and len(ctok) >= 5) else IDENTITY_HIGH_MATCH_THRESHOLD
            if score_candidate_match(dtok, ctok).similarity >= threshold:
                return True

    return False


def _build_darpan_record(
    idx: int,
    hit: SearchHit,
    candidate_domains: list[str] | None,
    *,
    is_portal: bool,
) -> EvidenceRecord:
    combined = f"{hit.title} {hit.snippet}"
    darpan_ids = DARPAN_ID_RE.findall(combined)
    office_bearers = [m.strip() for m in TRUSTEE_HINT_RE.findall(combined)]
    independence, specificity, reliability = classify_source_independence(
        hit, candidate_domains=candidate_domains
    )

    if is_portal:
        source_type = "ngodarpan_gov_in"
        confidence = 0.9 if darpan_ids else 0.78
        excerpt = f"Public NGO Darpan index hit: {hit.title} — {hit.snippet[:200]}"
    else:
        source_type = "published_darpan_id_web"
        if independence == "independent":
            confidence = 0.72
        elif independence == "associated":
            confidence = 0.62
        else:
            confidence = 0.55
        excerpt = (
            f"Published Darpan ID found on web ({independence}) — not live portal verified: "
            f"{', '.join(darpan_ids)} ({hit.title} — {hit.snippet[:160]})"
        )

    return EvidenceRecord(
        evidence_id=f"ev_darpan_{idx}",
        collector="ngodarpan_web_adapter",
        signal_key="governance",
        status=EvidenceStatus.OBSERVED,
        source_url=hit.url,
        excerpt=excerpt,
        retrieved_at=hit.retrieved_at,
        confidence=confidence,
        metadata={
            "registry_type": "darpan",
            "source_type": source_type,
            "source_independence": independence,
            "specificity": specificity,
            "reliability": reliability,
            "darpan_ids": darpan_ids,
            "office_bearers": office_bearers,
            "title": hit.title,
        },
    )


def _filter_darpan_hits(
    hits: list[SearchHit],
    match_names: list[str] | str,
    candidate_domains: list[str] | None = None,
    *,
    open_web_mode: bool = False,
) -> list[EvidenceRecord]:
    names_to_check = [match_names] if isinstance(match_names, str) else list(match_names)
    records: list[EvidenceRecord] = []
    for idx, hit in enumerate(hits):
        url_lower = hit.url.lower()
        is_portal = "ngodarpan.gov.in" in hit.domain.lower()
        if not open_web_mode and not is_portal:
            continue
        if is_portal and (url_lower.endswith(".pdf") or "/rss/" in url_lower or "/rsrc/" in url_lower):
            continue
        if not any(_darpan_hit_matches_org(name, hit.title, hit.snippet) for name in names_to_check):
            continue

        combined = f"{hit.title} {hit.snippet}"
        if not is_portal and not DARPAN_ID_RE.search(combined):
            continue

        records.append(
            _build_darpan_record(idx, hit, candidate_domains, is_portal=is_portal)
        )
    return records


async def fetch_darpan_web_records(
    org_name: str | None,
    existing_darpan_hits: list[SearchHit],
    tavily: TavilyProvider,
    candidate_domains: list[str] | None = None,
    classification: FundraiserClassification | None = None,
) -> tuple[EvidenceStatus, list[EvidenceRecord], str | None]:
    """Query public ngodarpan.gov.in index first, then open-web published Darpan IDs if needed."""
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

    skip_open_web = _is_darpan_not_applicable(classification)
    if skip_open_web and not existing_darpan_hits:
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

    candidate_terms = _build_darpan_candidate_terms(org_name, candidate_domains)
    match_names = list(dict.fromkeys([org_name, *candidate_terms]))
    records = _filter_darpan_hits(
        existing_darpan_hits,
        match_names,
        candidate_domains=candidate_domains,
        open_web_mode=False,
    )

    # Query 1 (Portal index): site:ngodarpan.gov.in "<clean_term>"
    if not records and hasattr(tavily, "search"):
        for term in candidate_terms:
            batch = await tavily.search(f'site:ngodarpan.gov.in "{term}"', max_results=5)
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
            records = _filter_darpan_hits(
                batch.hits,
                [org_name, term],
                candidate_domains=candidate_domains,
                open_web_mode=False,
            )
            if records:
                break

    # Query 2 (Open-web fallback): "<term>" "NGO Darpan" OR "Unique ID"
    if not records and not skip_open_web and hasattr(tavily, "search") and candidate_terms:
        primary_term = candidate_terms[0]
        web_batch = await tavily.search(
            f'"{primary_term}" "NGO Darpan" OR "Unique ID"', max_results=5
        )
        if web_batch.status == EvidenceStatus.UNAVAILABLE:
            return (
                EvidenceStatus.UNAVAILABLE,
                [
                    EvidenceRecord(
                        evidence_id="ev_darpan_unavail",
                        collector="ngodarpan_web_adapter",
                        signal_key="governance",
                        status=EvidenceStatus.UNAVAILABLE,
                        source_url="https://ngodarpan.gov.in",
                        excerpt=f"NGO Darpan web fallback search unavailable: {web_batch.error}",
                        retrieved_at=now,
                    )
                ],
                web_batch.error,
            )
        records = _filter_darpan_hits(
            web_batch.hits,
            match_names,
            candidate_domains=candidate_domains,
            open_web_mode=True,
        )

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
                    excerpt=f"Searched public NGO Darpan index and web references for '{org_name}'; no matching listing found.",
                    retrieved_at=now,
                    confidence=0.8,
                )
            ],
            None,
        )

    return EvidenceStatus.OBSERVED, records, None
