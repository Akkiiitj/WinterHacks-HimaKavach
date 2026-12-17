import re
from pydantic import BaseModel
from rapidfuzz import fuzz

from app.config.risk_rules import (
    IDENTITY_HIGH_MATCH_THRESHOLD,
    IDENTITY_MODERATE_MATCH_THRESHOLD,
    LEGAL_ENTITY_SUFFIXES,
)

NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
SPACE_RE = re.compile(r"\s+")


class IdentityMatchResult(BaseModel):
    original_a: str
    original_b: str
    normalized_a: str
    normalized_b: str
    similarity: float
    match_method: str
    is_strong_match: bool
    is_moderate_match: bool


def normalize_for_comparison(raw: str, strip_suffixes: bool = True) -> str:
    """Create comparison form while preserving caller's original string untouched."""
    cleaned = NON_ALNUM_RE.sub(" ", raw.lower())
    tokens = [t for t in SPACE_RE.split(cleaned.strip()) if t]
    if strip_suffixes:
        filtered = [t for t in tokens if t not in LEGAL_ENTITY_SUFFIXES]
        if filtered:
            tokens = filtered
    return " ".join(tokens)


def _initial_prefix_score(tokens_a: list[str], tokens_b: list[str]) -> float:
    """Support Indian bank-style initials (e.g., 'S K Iyer' vs 'Suresh Kumar Iyer').

    Treated strictly as a candidate match signal, never proof of identity.
    """
    if not tokens_a or not tokens_b:
        return 0.0

    shorter, longer = (tokens_a, tokens_b) if len(tokens_a) <= len(tokens_b) else (tokens_b, tokens_a)
    if len(shorter) < 2:
        return 0.0

    # Last token (surname/primary token) should match strongly
    if fuzz.ratio(shorter[-1], longer[-1]) < 82:
        return 0.0

    matched_prefix = 0
    j = 0
    for tok in shorter[:-1]:
        while j < len(longer) - 1:
            cand = longer[j]
            j += 1
            if tok == cand or (len(tok) == 1 and cand.startswith(tok)) or (len(cand) == 1 and tok.startswith(cand)):
                matched_prefix += 1
                break

    if matched_prefix == len(shorter) - 1:
        # Cap purely initial-expanded matches slightly below exact full-name equality
        return 0.88
    return 0.0


def match_names(name_a: str, name_b: str, strip_suffixes: bool = True) -> IdentityMatchResult:
    """Compare two entity or person names deterministically via normalisation, initials, and RapidFuzz."""
    norm_a = normalize_for_comparison(name_a, strip_suffixes=strip_suffixes)
    norm_b = normalize_for_comparison(name_b, strip_suffixes=strip_suffixes)

    if not norm_a or not norm_b:
        return IdentityMatchResult(
            original_a=name_a,
            original_b=name_b,
            normalized_a=norm_a,
            normalized_b=norm_b,
            similarity=0.0,
            match_method="empty_after_normalisation",
            is_strong_match=False,
            is_moderate_match=False,
        )

    fuzzy_score = fuzz.token_sort_ratio(norm_a, norm_b) / 100.0
    init_score = _initial_prefix_score(norm_a.split(), norm_b.split())

    if init_score > fuzzy_score:
        similarity = round(init_score, 4)
        method = "initial_expansion+surname_match"
    else:
        similarity = round(fuzzy_score, 4)
        method = "exact_normalised" if similarity >= 0.99 else "rapidfuzz_token_sort_ratio"

    return IdentityMatchResult(
        original_a=name_a,
        original_b=name_b,
        normalized_a=norm_a,
        normalized_b=norm_b,
        similarity=similarity,
        match_method=method,
        is_strong_match=similarity >= IDENTITY_HIGH_MATCH_THRESHOLD,
        is_moderate_match=similarity >= IDENTITY_MODERATE_MATCH_THRESHOLD,
    )
