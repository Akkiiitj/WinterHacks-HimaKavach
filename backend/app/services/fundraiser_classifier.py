import re

from app.models.investigation import FundraiserClassification, FundraiserType, ParsedUpiClaim
from app.providers.tavily_provider import SearchHit

NGO_KEYWORDS_RE = re.compile(
    r"\b(trust|foundation|society|samiti|sangathan|sanstha|sansthan|ngo|charitable|welfare|mission|80g|12a|darpan|fcra|sec(?:tion)?\s*8)\b",
    re.IGNORECASE,
)
REGISTRATION_CLAIM_RE = re.compile(
    r"\b(80\s?g|12\s?a[ab]?|darpan|fcra|registered\s+(?:ngo|trust|society)|regd\.?\s*(?:no|id)?|section\s*8)\b",
    re.IGNORECASE,
)
EMERGENCY_RE = re.compile(
    r"\b(urgent|emergency|medical|icu|hospital|flood|disaster|earthquake|cyclone|accident|surgery|critical)\b",
    re.IGNORECASE,
)
EVENT_RE = re.compile(
    r"\b(christmas|winter|new\s*year|langar|blanket\s*drive|food\s*drive|festive|diwali|eid|marathon|event|camp)\b",
    re.IGNORECASE,
)
COMMUNITY_GROUP_RE = re.compile(
    r"\b(community|student|students|college|campus|neighbourhood|neighborhood|volunteers?|club|youth|residents?|rw[a]?|group|run|collective)\b",
    re.IGNORECASE,
)
INDIVIDUAL_RE = re.compile(
    r"\b(personal|my\s+(?:brother|sister|father|mother|friend|family)|individual|helpline\s+by|for\s+my)\b",
    re.IGNORECASE,
)
PERSONAL_VPA_HANDLES = frozenset(
    {"ybl", "okicici", "oksbi", "okhdfcbank", "okaxis", "paytm", "ibl", "axl", "apl", "upi", "fbl"}
)


def classify_fundraiser(
    claim: ParsedUpiClaim,
    discovery_hits: list[SearchHit] | None = None,
    extra_text: str | None = None,
) -> FundraiserClassification:
    """Deterministically classify a fundraiser into one of the 6 allowed categories.

    Classification determines which governance/website checks are applicable;
    it never independently increases or decreases the risk score.
    """
    hits = discovery_hits or []
    parts = [claim.pn or "", claim.tn or "", claim.supplied_campaign_url or "", extra_text or ""]
    parts.extend(f"{h.title} {h.snippet}" for h in hits[:6])
    combined = " ".join(p for p in parts if p).strip()
    claim_only = " ".join(p for p in (claim.pn or "", claim.tn or "", extra_text or "") if p).strip()

    claims_formal_reg = bool(
        REGISTRATION_CLAIM_RE.search(claim_only)
        or claim.mc == "8398"
        or any("ngodarpan.gov.in" in h.domain for h in hits)
    )

    vpa_handle = claim.pa.split("@", 1)[-1].lower()
    is_personal_vpa = vpa_handle in PERSONAL_VPA_HANDLES and claim.mc in {None, "0000"}

    supporting_ids: list[str] = ["claim_qr"]
    if hits:
        supporting_ids.append("discovery_hits")

    ftype: FundraiserType = "unknown"
    conf = 0.45
    explanation = "Insufficient specific context to classify fundraiser structure."

    if claims_formal_reg or NGO_KEYWORDS_RE.search(combined):
        ftype = "registered_ngo"
        conf = 0.85 if claims_formal_reg else 0.72
        explanation = "Claim or public text references formal NGO/trust/charity terms or registration."
    elif EMERGENCY_RE.search(combined):
        ftype = "emergency_fundraiser"
        conf = 0.75
        explanation = "Appeal references urgent medical, flood, or disaster relief."
    elif COMMUNITY_GROUP_RE.search(combined):
        ftype = "informal_community_group"
        conf = 0.78
        explanation = (
            "Appeal describes a community, student, or volunteer group without formal NGO registration claims; "
            "NGO Darpan is treated as not_applicable unless registration is claimed."
        )
    elif EVENT_RE.search(combined):
        ftype = "event_based_fundraiser"
        conf = 0.72
        explanation = "Appeal describes a seasonal or event-based drive without formal NGO registration indicators."
    elif INDIVIDUAL_RE.search(combined) or (is_personal_vpa and claim.pn and len(claim.pn.split()) <= 3 and not NGO_KEYWORDS_RE.search(claim.pn)):
        ftype = "individual_fundraiser"
        conf = 0.68
        explanation = (
            "Personal-style UPI handle and individual naming without organisational indicators; "
            "NGO registration checks are treated as not_applicable."
        )

    return FundraiserClassification(
        fundraiser_type=ftype,
        classification_confidence=conf,
        claims_formal_registration=claims_formal_reg,
        supporting_evidence_ids=supporting_ids,
        explanation=explanation,
    )
