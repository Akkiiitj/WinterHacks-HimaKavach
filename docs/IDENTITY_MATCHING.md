# WinterGuard UPI — Fuzzy & Concatenated Entity Matching Architecture

## Why This Exists
In real Indian UPI donations, organisation names frequently appear concatenated without spaces, truncated by bank systems, combined with payment/donation affixes, or slightly misspelled:
- Bank QR `pn`: `AADARANATHEHOMEFORORPHANEDNEEDYST` (for `Aadarana`)
- UPI handle local-part: `aardanapayment@okaxis` or `supportaaradana@ybl`
- Website / campaign text: `Donate to AARDANAPAYMENT Foundation`

Exact whitespace token matching misses these leads across discovery, NGO Darpan matching, adverse search, and graph entity resolution.

---

## Multi-Stage Deterministic Pipeline (`identity_matcher.py`)

```text
Raw Text
  -> Stage 1: Normalisation (NFKC, diacritic fold, lowercase, punctuation/whitespace, suffix trace)
  -> Stage 2: Candidate Generation & Bounded Compound-Word Segmentation
  -> Stage 3: Strategy-Selected Fuzzy Matching (RapidFuzz + Char N-Gram Dice)
  -> Stage 4: Candidate Ranking & Ambiguity Detection
  -> Stage 5: Provenance Output (CandidateMatch; never auto-confirmed without independent evidence)
```

### Stage 1: Text Normalisation
- Applies Unicode `NFKC` + diacritic folding (`NFKD` ASCII normalization) so visually identical or accented characters match deterministically.
- Preserves the **original input string** alongside its `normalised_text` and records every transformation applied (`unicode_nfkc`, `lowercase`, `punctuation_removed`, `whitespace_normalised`, `suffixes_stripped:...`).
- Strips common charity/payment suffixes (`foundation`, `trust`, `society`, `charitable`, `samiti`, `seva`, `payment`, `donate`, `donation`, `charity`, etc.) **only** when non-suffix tokens remain.

### Stage 2: Concatenated & Compound-Word Analysis
- **Boundary Affix Peeling:** Deterministically peels known prefix/suffix tokens (`payment`, `donate`, `donation`, `support`, `foundation`, `trust`, `relief`, `home`, `charity`, etc.) from concatenated strings (`AARDANAPAYMENT` -> `["aardana", "payment"]`, `SUPPORTAARADANA` -> `["support", "aaradana"]`).
- **Bounded DP Segmentation:** Uses a deterministic bounded dynamic-programming splitter over known affixes + candidate entity tokens (capped at length 64), including multi-affix chains (`>= 10` chars across `>= 2` vocabulary words) with a leading proper-noun prefix and up to 3-char bank-truncated tails (`AADARANATHEHOMEFORORPHANEDNEEDYST` -> `["aadarana", "the", "home", "for", "orphaned", "needy", "st"]`).
- **Sliding-Window Prefix/Substring Extraction:** Scans longer unspaced strings (`AADARANATHEHOMEFORORPHANEDNEEDYST`) using bounded character windows around distinctive candidate tokens ($\ge 4$ characters).

### Stage 3: Fuzzy Matching Strategies & Thresholds
| Strategy | When Used | Guard / Threshold |
| :--- | :--- | :--- |
| `exact_normalised` | Identical normalised strings | `1.00` |
| `initial_expansion+surname_match` | Abbreviated Indian names (`S K Iyer` vs `Suresh Kumar Iyer`) | Capped at `0.88` (requires surname `fuzz.ratio >= 82`) |
| `compound_word_analysis` + `character_similarity` | Unspaced strings (`AARDANAPAYMENT` vs `Aaradana`) | Core token $\ge 4$ chars; sliding window + char bigram/trigram Dice + `fuzz.ratio` |
| `substring_matching` | Org embedded inside a longer sentence (`Support Aaradana winter relief`) | Whole-token boundary or compound affix match; capped below `1.0` |
| `rapidfuzz_token_sort_ratio` / `token_set_ratio` | Reordered multi-word org names | Token set gated by non-generic token overlap so unrelated words don't inflate score |

Default thresholds (configured in `app/config/risk_rules.py`):
- **Strong candidate threshold:** `0.82`
- **Moderate candidate threshold:** `0.65`
- **Ambiguity margin:** If the top two distinct candidates score within `0.06`, the match status becomes `ambiguous_manual_review`.

---

## False-Positive Protections & Limitations

1. **Minimum-Length Guard ($\ge 4$ chars):** Short tokens (`< 4` chars such as `aid`, `om`, `ng`) are blocked from concatenated/partial fuzzy matching so they cannot match inside unrelated words (`paid`, `home`).
2. **Generic-Word Stop List:** Common terms (`trust`, `foundation`, `seva`, `care`, `help`, `india`, `home`, `drive`, `blanket`, `winter`, `neighborhood`, `payment`, `donate`) **never** qualify as standalone matches.
3. **Non-Affix Suffix Guard:** Words like `"Several"` vs `"Seva"` or `"Hopefully"` vs `"Hope"` are rejected because `"ral"` / `"fully"` are not valid compound affixes and standalone character ratios fall below threshold.
4. **Lexical Match $\neq$ Identity Proof (Non-Negotiable):**
   - A lexical/compound match **always** emits `relationship_status = "candidate"` (represented in the graph as `status = "inferred"`).
   - It **never** promotes `COLLECTS_VIA` or `HAS_DOMAIN` to `observed`, and **never** reduces the Risk score (`R`).
   - Only independent evidence (corroborated domain VPA match, Darpan record, or authorised PSP integration) can corroborate a relationship (`promote_candidate_relationship`).

---

## Integration Points Across the Pipeline
- **`services/identity_matcher.py`:** Core multi-stage matcher, `CandidateMatch`, `match_names`, `rank_entity_candidates`, and `promote_candidate_relationship`.
- **`services/discovery.py`:** Segments concatenated QR `pn` / `vpa_local` strings when matching candidate domain roots (`aadarana.org`, `helpageindia.org`) while keeping generic-word protection intact.
- **`collectors/registries/ngodarpan_web_adapter.py`:** Uses compound/distinctive candidate matching in `_darpan_hit_matches_org` so concatenated names (`AadaranaHome`, `AARDANAPAYMENT`) match Darpan records cleanly.
- **`collectors/adverse_search.py`:** Fixes single-token / concatenated org name matching (replacing the `len(pn_tokens) >= 2` restriction with length-guarded candidate matching).
- **`services/graph_engine.py`:** Uses compound matching for `public_title_sim`, `screen_name` checks, and `inferred` lexical candidate edges (`MATCHES_IDENTITY`) without altering `EdgeStatus` or reducing risk.
