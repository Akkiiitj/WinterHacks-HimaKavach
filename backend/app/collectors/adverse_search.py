from datetime import datetime, timezone
import re
import time

from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import ParsedUpiClaim
from app.providers.tavily_provider import TavilyProvider

ADVERSE_WORD_RE = re.compile(
    r"\b(fraud|fraudulent|scam|scammed|scammer|fake|fir|cybercrime|cheated|embezzlement|arrested|chargesheet)\b",
    re.IGNORECASE,
)
AWARENESS_CONTEXT_RE = re.compile(
    r"\b(digital\s+literacy|digital\s+independence|anti[\-\s]?fraud|cyber\s+safety|online\s+safety|safer\s+internet|awareness\s+program|empowering\s+older|share\s+their\s+expertise)\b",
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


async def collect_adverse_search(claim: ParsedUpiClaim, tavily: TavilyProvider) -> CollectorOutcome:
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
    pn_tokens = [t.lower() for t in re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn or "").split() if len(t) > 2]

    for idx, hit in enumerate(batch.hits):
        combined = f"{hit.title} {hit.snippet}"
        text_lower = combined.lower()
        # Require whole-word adverse match (never match 'fir' inside 'first' or 'confirm')
        if not ADVERSE_WORD_RE.search(combined):
            continue
        if AWARENESS_CONTEXT_RE.search(combined):
            continue
        matches_subject = pa_lower in text_lower or (
            len(pn_tokens) >= 2 and sum(1 for t in pn_tokens if t in text_lower) >= 2
        )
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
