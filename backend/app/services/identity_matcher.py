import re
from typing import Literal
import unicodedata
from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from app.config.risk_rules import (
    COMPOUND_AFFIX_VOCAB,
    GENERIC_NON_DISTINCTIVE_WORDS,
    IDENTITY_AMBIGUITY_MARGIN,
    IDENTITY_HIGH_MATCH_THRESHOLD,
    IDENTITY_MIN_COMPOUND_LEN,
    IDENTITY_MODERATE_MATCH_THRESHOLD,
    LEGAL_ENTITY_SUFFIXES,
)

NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
SPACE_RE = re.compile(r"\s+")
PERCENT_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")

STRIPPABLE_SUFFIXES = frozenset(LEGAL_ENTITY_SUFFIXES) | frozenset(
    {"payment", "payments", "donate", "donation", "donations", "pay", "charity"}
)


class NormalisedTextResult(BaseModel):
    """Deterministic normalisation record preserving original text and transformations."""

    original_text: str
    normalised_text: str
    tokens: list[str] = Field(default_factory=list)
    transformations: list[str] = Field(default_factory=list)


class IdentityMatchResult(BaseModel):
    """Backward-compatible pairwise match result."""

    original_a: str
    original_b: str
    normalized_a: str
    normalized_b: str
    similarity: float
    match_method: str
    is_strong_match: bool
    is_moderate_match: bool


class CandidateMatch(BaseModel):
    """Structured provenance-first candidate match emitted by the multi-stage matcher."""

    candidate_entity: str
    matched_text: str
    normalised_text: str
    transformations: list[str] = Field(default_factory=list)
    possible_tokens: list[str] = Field(default_factory=list)
    match_methods: list[str] = Field(default_factory=list)
    similarity: float = Field(ge=0.0, le=1.0)
    relationship_status: Literal["candidate", "ambiguous_manual_review", "confirmed"] = "candidate"
    evidence_ids: list[str] = Field(default_factory=list)
    explanation: str


def normalize_text_with_trace(raw: str, strip_suffixes: bool = True) -> NormalisedTextResult:
    """Deterministically normalise text while preserving original input and transformation log."""
    transforms: list[str] = []

    nfkc = unicodedata.normalize("NFKC", raw)
    if nfkc != raw:
        transforms.append("unicode_nfkc")

    # Fold diacritics (e.g., accented Latin transliterations) cleanly to ASCII base letters
    nfkd = unicodedata.normalize("NFKD", nfkc)
    folded = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    if folded != nfkc:
        transforms.append("diacritic_fold")

    unpercent = PERCENT_ESCAPE_RE.sub(" ", folded)
    lowered = unpercent.lower()
    if lowered != folded:
        transforms.append("lowercase")

    no_punct = NON_ALNUM_RE.sub(" ", lowered)
    if no_punct != lowered:
        transforms.append("punctuation_removed")

    collapsed = SPACE_RE.sub(" ", no_punct.strip())
    if collapsed != no_punct:
        transforms.append("whitespace_normalised")

    tokens = [t for t in collapsed.split(" ") if t]
    if strip_suffixes and tokens:
        filtered = [t for t in tokens if t not in STRIPPABLE_SUFFIXES]
        if filtered:
            if len(filtered) < len(tokens):
                removed = [t for t in tokens if t in STRIPPABLE_SUFFIXES]
                transforms.append(f"suffixes_stripped:{','.join(removed)}")
            tokens = filtered

    return NormalisedTextResult(
        original_text=raw,
        normalised_text=" ".join(tokens),
        tokens=tokens,
        transformations=transforms,
    )


def normalize_for_comparison(raw: str, strip_suffixes: bool = True) -> str:
    """Create comparison form while preserving caller's original string untouched."""
    return normalize_text_with_trace(raw, strip_suffixes=strip_suffixes).normalised_text


def char_ngram_dice(a: str, b: str, n: int = 2) -> float:
    """Symmetric character n-gram Dice similarity in [0.0, 1.0]."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) < n or len(b) < n:
        return fuzz.ratio(a, b) / 100.0
    grams_a = {a[i : i + n] for i in range(len(a) - n + 1)}
    grams_b = {b[i : i + n] for i in range(len(b) - n + 1)}
    if not grams_a or not grams_b:
        return 0.0
    return round((2.0 * len(grams_a & grams_b)) / (len(grams_a) + len(grams_b)), 4)


def _peel_affix_boundaries(word: str) -> tuple[list[str], str, bool]:
    """Deterministically peel known prefix/suffix affixes from an unspaced string."""
    prefixes: list[str] = []
    suffixes: list[str] = []
    core = word.lower()
    peeled = False

    for _ in range(6):
        changed = False
        for affix in COMPOUND_AFFIX_VOCAB:
            if len(core) > len(affix) + 2 and core.startswith(affix):
                prefixes.append(affix)
                core = core[len(affix) :]
                changed = True
                peeled = True
                break
        if changed:
            continue
        for affix in COMPOUND_AFFIX_VOCAB:
            if len(core) > len(affix) + 2 and core.endswith(affix):
                suffixes.insert(0, affix)
                core = core[: -len(affix)]
                changed = True
                peeled = True
                break
        if not changed:
            break

    tokens = [*prefixes, *([core] if core else []), *suffixes]
    return tokens, core, peeled


def segment_compound_word(word: str, extra_vocab: list[str] | None = None) -> list[str]:
    """Bounded deterministic segmentation of concatenated strings into plausible tokens."""
    clean = NON_ALNUM_RE.sub("", word.lower()).strip()
    if not clean:
        return []
    if len(clean) <= 3:
        return [clean]

    # Cap DP input length so runtime stays strictly bounded
    bounded = clean[:64]
    vocab = set(COMPOUND_AFFIX_VOCAB)
    if extra_vocab:
        for v in extra_vocab:
            v_clean = NON_ALNUM_RE.sub("", v.lower()).strip()
            if len(v_clean) >= IDENTITY_MIN_COMPOUND_LEN:
                vocab.add(v_clean)

    # DP maximizing covered vocabulary characters while keeping leftover core chunks intact
    n = len(bounded)
    dp: list[tuple[int, list[str]] | None] = [None] * (n + 1)
    dp[0] = (0, [])

    # First try boundary affix peeling (great when an unknown/misspelled core is attached to known affixes)
    peeled_tokens, core, was_peeled = _peel_affix_boundaries(bounded)

    # Also run bounded DP when extra_vocab is supplied or to split multi-affix tails
    for i in range(n):
        if dp[i] is None:
            continue
        cov_i, toks_i = dp[i]  # type: ignore[misc]
        for w in vocab:
            end = i + len(w)
            if end <= n and bounded[i:end] == w:
                cand_cov = cov_i + len(w)
                cur = dp[end]
                if cur is None or cand_cov > cur[0]:
                    dp[end] = (cand_cov, [*toks_i, w])
        # Allow a single unmatched character advance only at penalty 0 if needed to bridge typos
        nxt = dp[i + 1]
        if nxt is None or cov_i > nxt[0]:
            dp[i + 1] = (cov_i, toks_i)

    dp_best = dp[n]
    has_multi_affix_chain = bool(
        not extra_vocab and dp_best and dp_best[0] >= 10 and len(dp_best[1]) >= 2
    )
    if dp_best and dp_best[0] >= 4 and (extra_vocab or has_multi_affix_chain):
        matched = dp_best[1]
        if matched and (has_multi_affix_chain or any(m in (extra_vocab or []) for m in matched)):
            rebuilt: list[str] = []
            cursor = 0
            valid_affix_split = True
            for tok in matched:
                idx = bounded.find(tok, cursor)
                if idx > cursor:
                    gap = bounded[cursor:idx]
                    gap_toks, gap_core, gap_peeled = _peel_affix_boundaries(gap)
                    # Allow a single leading proper-noun prefix (e.g., 'aadarana' before 'thehomefororphanedneedy')
                    # when DP matched >= 2 known compound words covering >= 10 characters.
                    allow_leading_name = bool(has_multi_affix_chain and cursor == 0 and len(gap) >= 3)
                    if gap_core and gap_core not in COMPOUND_AFFIX_VOCAB and not gap_peeled and not allow_leading_name:
                        valid_affix_split = False
                        break
                    rebuilt.extend(gap_toks if (gap_toks and gap_peeled) else [gap])
                rebuilt.append(tok)
                cursor = idx + len(tok)
            if valid_affix_split and cursor < n:
                tail = bounded[cursor:]
                tail_toks, tail_core, tail_peeled = _peel_affix_boundaries(tail)
                # Allow <=3-char bank-truncated tails when DP already covered >=10 chars,
                # while rejecting common English suffixes like 'hopefully' -> ['hope', 'fully'].
                if tail_core and tail_core not in COMPOUND_AFFIX_VOCAB and not tail_peeled:
                    if not (len(tail_core) <= 3 and dp_best[0] >= 10):
                        valid_affix_split = False
                if valid_affix_split:
                    rebuilt.extend(tail_toks if (tail_toks and tail_peeled) else [tail])
            if valid_affix_split:
                return [t for t in rebuilt if t]

    if was_peeled and core:
        return peeled_tokens
    return peeled_tokens if peeled_tokens else [bounded]


def _distinctive_tokens(tokens: list[str]) -> list[str]:
    distinct = [
        t for t in tokens if len(t) >= IDENTITY_MIN_COMPOUND_LEN and t not in GENERIC_NON_DISTINCTIVE_WORDS
    ]
    if distinct:
        return distinct
    return [t for t in tokens if len(t) >= IDENTITY_MIN_COMPOUND_LEN]


def _best_compound_token_similarity(
    entity_tok: str,
    target_segment: str,
    has_affix_context: bool,
) -> tuple[float, list[str]]:
    """Compare one distinctive entity token (>=4 chars) against a candidate token/segment."""
    if len(entity_tok) < IDENTITY_MIN_COMPOUND_LEN or len(target_segment) < IDENTITY_MIN_COMPOUND_LEN:
        return 0.0, []

    if entity_tok == target_segment:
        score = 0.91 if has_affix_context else 0.93
        methods = ["compound_word_analysis", "substring_matching"] if has_affix_context else ["token_matching"]
        return score, methods

    # Direct spelling variation comparison when lengths are comparable
    if abs(len(entity_tok) - len(target_segment)) <= 2:
        r = fuzz.ratio(entity_tok, target_segment) / 100.0
        d = char_ngram_dice(entity_tok, target_segment, n=2)
        blended = round(0.62 * r + 0.38 * d, 4)
        # Require strong similarity so common words like 'several' vs 'seva' don't match
        threshold = 0.78 if has_affix_context else 0.84
        if blended >= threshold:
            methods = ["character_similarity", "fuzzy_matching"]
            if has_affix_context:
                methods.insert(0, "compound_word_analysis")
            return min(0.92, blended), methods

    # Bounded sliding-window check ONLY when target_segment is a long unspaced string
    # and either affix context exists or entity_tok is sufficiently distinctive (>= 5 chars)
    if len(target_segment) > len(entity_tok) and (has_affix_context or len(entity_tok) >= 5):
        best_win = 0.0
        best_slice = ""
        for wlen in (len(entity_tok) - 1, len(entity_tok), len(entity_tok) + 1):
            if wlen < IDENTITY_MIN_COMPOUND_LEN or wlen > len(target_segment):
                continue
            for start in range(0, len(target_segment) - wlen + 1):
                sub = target_segment[start : start + wlen]
                r = fuzz.ratio(entity_tok, sub) / 100.0
                d = char_ngram_dice(entity_tok, sub, n=2)
                sc = 0.65 * r + 0.35 * d
                if sc > best_win:
                    best_win = sc
                    best_slice = sub
        # Require near-prefix/boundary alignment or >= 0.86 window match to avoid random mid-word collisions
        if best_win >= 0.86 and best_slice:
            # Guard against English common-word derivatives like 'hopefully' vs 'hope'
            remainder = target_segment.replace(best_slice, "", 1)
            rem_toks = segment_compound_word(remainder) if remainder else []
            rem_is_affix = not remainder or all(t in COMPOUND_AFFIX_VOCAB for t in rem_toks)
            if rem_is_affix or len(entity_tok) >= 6:
                return round(min(0.89, best_win * 0.94), 4), [
                    "compound_word_analysis",
                    "substring_matching",
                    "character_similarity",
                ]

    return 0.0, []


def _initial_prefix_score(tokens_a: list[str], tokens_b: list[str]) -> float:
    """Support Indian bank-style initials (e.g., 'S K Iyer' vs 'Suresh Kumar Iyer').

    Treated strictly as a candidate match signal, never proof of identity.
    """
    if not tokens_a or not tokens_b:
        return 0.0

    shorter, longer = (tokens_a, tokens_b) if len(tokens_a) <= len(tokens_b) else (tokens_b, tokens_a)
    if len(shorter) < 2:
        return 0.0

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
        return 0.88
    return 0.0


def score_candidate_match(
    candidate_entity: str,
    input_text: str,
    evidence_ids: list[str] | None = None,
) -> CandidateMatch:
    """Run the multi-stage deterministic matching pipeline for one candidate entity vs raw text."""
    ent_norm = normalize_text_with_trace(candidate_entity, strip_suffixes=True)
    txt_norm = normalize_text_with_trace(input_text, strip_suffixes=False)
    txt_stripped = normalize_text_with_trace(input_text, strip_suffixes=True)

    if not ent_norm.normalised_text or not txt_norm.normalised_text:
        return CandidateMatch(
            candidate_entity=candidate_entity,
            matched_text=input_text,
            normalised_text=txt_norm.normalised_text,
            transformations=txt_norm.transformations,
            possible_tokens=txt_norm.tokens,
            match_methods=["empty_after_normalisation"],
            similarity=0.0,
            relationship_status="candidate",
            evidence_ids=evidence_ids or [],
            explanation="Empty text after normalisation; no lexical match generated.",
        )

    # 1. Exact normalised match
    if ent_norm.normalised_text == txt_stripped.normalised_text:
        return CandidateMatch(
            candidate_entity=candidate_entity,
            matched_text=input_text,
            normalised_text=txt_norm.normalised_text,
            transformations=txt_norm.transformations,
            possible_tokens=txt_stripped.tokens,
            match_methods=["exact_normalised"],
            similarity=1.0,
            relationship_status="candidate",
            evidence_ids=evidence_ids or [],
            explanation=f"Exact normalised match with '{candidate_entity}' (lexical lead only; not verified identity).",
        )

    # 2. Initials & abbreviations
    init_score = _initial_prefix_score(ent_norm.tokens, txt_stripped.tokens)
    if init_score >= IDENTITY_HIGH_MATCH_THRESHOLD:
        return CandidateMatch(
            candidate_entity=candidate_entity,
            matched_text=input_text,
            normalised_text=txt_norm.normalised_text,
            transformations=txt_norm.transformations,
            possible_tokens=txt_stripped.tokens,
            match_methods=["initial_expansion+surname_match"],
            similarity=round(init_score, 4),
            relationship_status="candidate",
            evidence_ids=evidence_ids or [],
            explanation=f"Initial/abbreviation alignment with '{candidate_entity}' (candidate lead only).",
        )

    # 3. Compound-word segmentation across all tokens in input_text
    distinct_ent_tokens = _distinctive_tokens(ent_norm.tokens)
    # If entity is purely short/generic tokens (e.g. 'Seva Trust'), require >= 4 char tokens only
    if not distinct_ent_tokens:
        return CandidateMatch(
            candidate_entity=candidate_entity,
            matched_text=input_text,
            normalised_text=txt_norm.normalised_text,
            transformations=txt_norm.transformations,
            possible_tokens=txt_norm.tokens,
            match_methods=["insufficient_distinctive_tokens"],
            similarity=0.0,
            relationship_status="candidate",
            evidence_ids=evidence_ids or [],
            explanation="Entity has no distinctive >=4-char non-generic tokens; skipped to prevent false positives.",
        )

    segmented_tokens: list[str] = []
    has_affix_split = False
    for raw_tok in txt_norm.tokens:
        if len(raw_tok) >= 6:
            segs = segment_compound_word(raw_tok, extra_vocab=distinct_ent_tokens)
            if len(segs) > 1:
                has_affix_split = True
            segmented_tokens.extend(segs)
        else:
            segmented_tokens.append(raw_tok)

    # 4. Token-level & compound candidate matching for distinctive entity tokens
    best_tok_scores: list[float] = []
    methods_used: list[str] = []
    for etok in distinct_ent_tokens:
        best_for_tok = 0.0
        best_methods_tok: list[str] = []
        for cand_seg in segmented_tokens:
            sc, m_list = _best_compound_token_similarity(
                etok,
                cand_seg,
                has_affix_context=has_affix_split or len(txt_norm.tokens) > 1,
            )
            if sc > best_for_tok:
                best_for_tok = sc
                best_methods_tok = m_list
        best_tok_scores.append(best_for_tok)
        for m in best_methods_tok:
            if m not in methods_used:
                methods_used.append(m)

    compound_avg = round(sum(best_tok_scores) / len(best_tok_scores), 4) if best_tok_scores else 0.0

    # 5. Multi-token order / set fuzzy check (gated by distinctive overlap)
    sort_ratio = fuzz.token_sort_ratio(ent_norm.normalised_text, txt_stripped.normalised_text) / 100.0
    set_ratio = fuzz.token_set_ratio(ent_norm.normalised_text, txt_stripped.normalised_text) / 100.0
    # Never let token_set_ratio alone score high unless distinctive token coverage agrees
    multi_token_score = round(0.65 * sort_ratio + 0.35 * min(set_ratio, max(sort_ratio + 0.2, compound_avg)), 4)

    if compound_avg >= multi_token_score and compound_avg > 0.0:
        final_sim = compound_avg
        if not methods_used:
            methods_used = ["compound_word_analysis"]
    elif len(distinct_ent_tokens) == 1 and len(txt_stripped.tokens) == 1 and compound_avg >= 0.78:
        final_sim = round(max(compound_avg, multi_token_score), 4)
        for m in ("character_similarity", "fuzzy_matching"):
            if m not in methods_used:
                methods_used.append(m)
    else:
        final_sim = multi_token_score
        methods_used = ["rapidfuzz_token_sort_ratio"]
        if set_ratio > sort_ratio:
            methods_used.append("rapidfuzz_token_set_ratio")

    # Apply conservative guard when distinctive tokens didn't actually match
    if min(best_tok_scores, default=0.0) == 0.0 and len(distinct_ent_tokens) == 1 and final_sim < 0.80:
        final_sim = min(final_sim, 0.55)

    explanation = (
        f"Possible match to '{candidate_entity}' via {', '.join(methods_used)} "
        f"(similarity={round(final_sim, 3)}; lexical lead only, requires independent corroboration)."
        if final_sim >= IDENTITY_MODERATE_MATCH_THRESHOLD
        else f"Low lexical similarity ({round(final_sim, 3)}) to '{candidate_entity}'."
    )

    return CandidateMatch(
        candidate_entity=candidate_entity,
        matched_text=input_text,
        normalised_text=txt_norm.normalised_text,
        transformations=txt_norm.transformations,
        possible_tokens=segmented_tokens,
        match_methods=methods_used,
        similarity=round(final_sim, 4),
        relationship_status="candidate",
        evidence_ids=evidence_ids or [],
        explanation=explanation,
    )


def rank_entity_candidates(
    candidate_entities: list[str],
    input_text: str,
    min_similarity: float = IDENTITY_MODERATE_MATCH_THRESHOLD,
    evidence_ids: list[str] | None = None,
) -> list[CandidateMatch]:
    """Score, rank, and flag ambiguous multi-candidate matches for manual review."""
    scored = [
        score_candidate_match(entity, input_text, evidence_ids=evidence_ids)
        for entity in candidate_entities
    ]
    plausible = [c for c in scored if c.similarity >= min_similarity]
    plausible.sort(key=lambda c: c.similarity, reverse=True)

    if len(plausible) >= 2 and (plausible[0].similarity - plausible[1].similarity) <= IDENTITY_AMBIGUITY_MARGIN:
        for item in plausible[:2]:
            item.relationship_status = "ambiguous_manual_review"
            item.explanation += " Ambiguous: multiple candidate organisations scored within tolerance; requires manual review."

    return plausible


def promote_candidate_relationship(
    candidate: CandidateMatch,
    independent_evidence_ids: list[str],
    is_corroborated: bool,
) -> CandidateMatch:
    """Promote a lexical candidate ONLY when backed by independent corroborated evidence."""
    if not independent_evidence_ids or not is_corroborated:
        return candidate
    if candidate.relationship_status == "ambiguous_manual_review":
        return candidate
    return candidate.model_copy(
        update={
            "relationship_status": "confirmed",
            "evidence_ids": list(dict.fromkeys([*candidate.evidence_ids, *independent_evidence_ids])),
            "explanation": f"{candidate.explanation} Promoted with independent corroboration ({', '.join(independent_evidence_ids)}).",
        }
    )


def match_names(name_a: str, name_b: str, strip_suffixes: bool = True) -> IdentityMatchResult:
    """Backward-compatible deterministic name matcher supporting compound words, initials, and RapidFuzz."""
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

    if norm_a == norm_b:
        return IdentityMatchResult(
            original_a=name_a,
            original_b=name_b,
            normalized_a=norm_a,
            normalized_b=norm_b,
            similarity=1.0,
            match_method="exact_normalised",
            is_strong_match=True,
            is_moderate_match=True,
        )

    init_score = _initial_prefix_score(norm_a.split(), norm_b.split())
    if init_score >= IDENTITY_HIGH_MATCH_THRESHOLD:
        return IdentityMatchResult(
            original_a=name_a,
            original_b=name_b,
            normalized_a=norm_a,
            normalized_b=norm_b,
            similarity=round(init_score, 4),
            match_method="initial_expansion+surname_match",
            is_strong_match=True,
            is_moderate_match=True,
        )

    # Evaluate symmetrically so shorter org name inside longer/concatenated text is detected cleanly
    c_ab = score_candidate_match(name_a, name_b)
    c_ba = score_candidate_match(name_b, name_a)
    best = c_ab if c_ab.similarity >= c_ba.similarity else c_ba

    fuzzy_sort = fuzz.token_sort_ratio(norm_a, norm_b) / 100.0
    if fuzzy_sort > best.similarity:
        similarity = round(fuzzy_sort, 4)
        method = "rapidfuzz_token_sort_ratio"
    else:
        similarity = best.similarity
        method = "+".join(best.match_methods) if best.match_methods else "rapidfuzz_token_sort_ratio"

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
