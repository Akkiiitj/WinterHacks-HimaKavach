from datetime import datetime, timezone
import re
import time

from app.config.risk_rules import GENERIC_NON_DISTINCTIVE_WORDS, IDENTITY_HIGH_MATCH_THRESHOLD
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import ParsedUpiClaim
from app.providers.tavily_provider import TavilyProvider
from app.services.identity_matcher import (
    normalize_text_with_trace,
    score_candidate_match,
    segment_compound_word,
)

ADVERSE_WORD_RE = re.compile(
    r"\b(fraud|fraudulent|scam|scammed|scammer|fake|fir|cybercrime|cheated|embezzlement|arrested|chargesheet)\b",
    re.IGNORECASE,
)
AWARENESS_CONTEXT_RE = re.compile(
    r"\b("
    r"digital\s+literacy|digital\s+independence|anti[\-\s]?fraud|cyber\s+safety|"
    r"online\s+safety|safer\s+internet|awareness\s+program|empowering\s+older|"
    r"share\s+their\s+expertise|"
    r"safety\s+guide|scams?\s+targeting|have\s+you\s+ever\s+received|"
    r"escaped\s+a\s+fraud|tips\s+for\s+spotting|how\s+to\s+(?:tell\s+if|avoid)|"
    r"urge\s+warning|protect\s+yourself\s+from"
    r")\b",
    re.IGNORECASE,
)
CREDIBLE_DOMAIN_HINTS = (
    ".gov.in",
    ".nic.in",
    "thehindu.com",
    "indianexpress.com",
    "timesofindia.indiatimes.com",
    "hindustantimes.com",
    "ndtv.com",
    "livemint.com",
    "deccanherald.com",
    "reuters.com",
)


async def collect_adverse_search(claim: ParsedUpiClaim, tavily: TavilyProvider,excluded_domains: set[str] | list[str] | None = None) -> CollectorOutcome:
    """Search Tavily for credible adverse notices/complaints without conflating unverified chatter."""
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    query = f'"{claim.pa}" (fraud OR scam OR FIR OR complaint OR cybercrime)'
    if claim.pn:
        clean_pn = re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn).strip()
        query = f'("{clean_pn}" OR "{claim.pa}") (fraud OR scam OR FIR OR complaint OR cybercrime)'

    batch = await tavily.search(query, max_results=5)
    if batch.status == EvidenceStatus.UNAVAILABLE:
        return CollectorOutcome(
            collector="adverse_search",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=batch.error,
            records=[
                EvidenceRecord(
                    evidence_id="ev_adverse_unavail",
                    collector="adverse_search",
                    signal_key="adverse_media",
                    status=EvidenceStatus.UNAVAILABLE,
                    excerpt=f"Adverse media search unavailable: {batch.error}",
                    retrieved_at=now,
                    confidence=0.0,
                )
            ],
        )

    records: list[EvidenceRecord] = []
    pa_lower = claim.pa.lower()
    clean_pn = re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn or "").strip()
    pn_norm_tokens = normalize_text_with_trace(clean_pn, strip_suffixes=True).tokens if clean_pn else []
    distinct_pn_tokens = [
        t for t in pn_norm_tokens if len(t) >= 4 and t not in GENERIC_NON_DISTINCTIVE_WORDS
    ]
    is_single_concat = len(pn_norm_tokens) == 1 and len(pn_norm_tokens[0]) >= 6
    if is_single_concat:
        for seg in segment_compound_word(pn_norm_tokens[0]):
            if len(seg) >= 4 and seg not in GENERIC_NON_DISTINCTIVE_WORDS and seg not in distinct_pn_tokens:
                distinct_pn_tokens.append(seg)
    own_domains = {d.lower().removeprefix("www.") for d in (excluded_domains or ())}
    for idx, hit in enumerate(batch.hits):
        combined = f"{hit.title} {hit.snippet}"
        text_lower = combined.lower()
        hit_domain = (hit.domain or "").lower().removeprefix("www.")
        if own_domains and any(hit_domain == d or hit_domain.endswith(f".{d}") for d in own_domains):
            continue
        if clean_pn and re.search(rf"^{re.escape(clean_pn)}\s+on\s+(instagram|facebook|x|twitter|linkedin|youtube)\b", hit.title, re.IGNORECASE):
            continue
        # Require whole-word adverse match (never match 'fir' inside 'first' or 'confirm')
        if not ADVERSE_WORD_RE.search(combined):
            continue
        if AWARENESS_CONTEXT_RE.search(combined):
            continue
        required_toks = 1 if is_single_concat else (min(2, len(distinct_pn_tokens)) if distinct_pn_tokens else 0)
        tok_match = bool(
            distinct_pn_tokens and sum(1 for t in distinct_pn_tokens if re.search(rf"\b{re.escape(t)}\b", text_lower)) >= required_toks
        )
        title_tokens = [
            t for t in normalize_text_with_trace(hit.title, strip_suffixes=True).tokens
            if len(t) >= 4 and t not in GENERIC_NON_DISTINCTIVE_WORDS
        ]
        fuzzy_hit_match = bool(
            clean_pn
            and (distinct_pn_tokens or len(pn_norm_tokens) >= 1)
            and (
                score_candidate_match(clean_pn, hit.title).similarity >= IDENTITY_HIGH_MATCH_THRESHOLD
                or any(score_candidate_match(t, clean_pn).similarity >= 0.80 for t in title_tokens)
            )
        )
        matches_subject = pa_lower in text_lower or tok_match or fuzzy_hit_match
        if not matches_subject:
            continue

        is_credible = any(hint in hit.domain for hint in CREDIBLE_DOMAIN_HINTS)
        records.append(
            EvidenceRecord(
                evidence_id=f"ev_adverse_{idx}",
                collector="adverse_search",
                signal_key="adverse_media",
                status=EvidenceStatus.OBSERVED if is_credible else EvidenceStatus.MANUAL_REVIEW,
                source_url=hit.url,
                excerpt=f"[{hit.title}] {hit.snippet[:220]}",
                retrieved_at=hit.retrieved_at,
                confidence=0.85 if is_credible else 0.5,
                metadata={
                    "title": hit.title,
                    "domain": hit.domain,
                    "is_credible_source": is_credible,
                },
            )
        )

    if not records:
        records.append(
            EvidenceRecord(
                evidence_id="ev_adverse_clean",
                collector="adverse_search",
                signal_key="adverse_media",
                status=EvidenceStatus.OBSERVED,
                source_url="https://api.tavily.com/search",
                excerpt="Adverse search completed cleanly; no matching scam, FIR, or regulatory warnings found.",
                retrieved_at=now,
                confidence=0.8,
                metadata={"is_clean": True, "query": query},
            )
        )

    return CollectorOutcome(
        collector="adverse_search",
        status=EvidenceStatus.OBSERVED,
        duration_ms=round((time.perf_counter() - t0) * 1000, 2),
        source_count=len(batch.hits),
        records=records,
    )
