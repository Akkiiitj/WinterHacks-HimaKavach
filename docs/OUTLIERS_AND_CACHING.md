# WinterGuard UPI — Outlier Classification, Source Independence & Latency Caching

## Overview
This phase extends the V1 pipeline (without changing the technology stack or adding Redis/S3/unofficial scraping) to solve three real-world problems:
1. **Outlier fundraisers:** Community groups, student blanket drives, and individual emergency appeals should not be penalized for lacking NGO Darpan registration or an institutional website unless they explicitly claim formal registration.
2. **Social & public source independence:** Repeated self-published claims or generic social comments (`"Great work!"`) must not inflate verification confidence.
3. **Latency reduction:** Concurrent Darpan execution, two-phase website crawling with early exit, and SQLite/DynamoDB TTL caching cut repeat and live turnaround times.

---

## 1. Fundraiser Classifier & `not_applicable` Coverage Math

`app/services/fundraiser_classifier.py` deterministically classifies each appeal into **one of six fixed categories**:
- `registered_ngo`
- `informal_community_group`
- `individual_fundraiser`
- `event_based_fundraiser`
- `emergency_fundraiser`
- `unknown`

It also computes `claims_formal_registration` (`True` when QR metadata, notes, or context mention `80G`, `12A`, `Darpan`, `FCRA`, `Section 8`, or MCC `8398`).

### Applicability Rules
| Check / Signal | `registered_ngo` or `claims_formal_registration=True` | Informal / Individual / Event without NGO claim |
|---|---|---|
| **NGO Darpan (`registry_adapter`)** | Executed (`observed`, `not_found`, `manual_review`, or `unavailable`) | Marked **`not_applicable`** (skipped cleanly, `0 ms`) |
| **Grassroots multi-year coordinator fallback** | Evaluated | If multi-year history + named coordinator exist, Governance promotes to `observed` grassroots (`0.45` sub-risk); otherwise **`not_applicable`** |
| **Optional `web_domain` when absent** | `missing` (remains in denominator) | **`not_applicable`** (excluded from denominator when no website exists) |

### Coverage Formula (`risk_engine.py`)
```text
Cov = sum(weight for s in signals if s.counts_toward_coverage)
      / sum(weight for s in signals if s.status != "not_applicable")
```
- Classification **never** lowers Observed Risk (`R`) directly.
- Sparse informal fundraisers without public VPA linkage still trigger `HR-2_INSUFFICIENT_EVIDENCE_GATE` and/or `HR-3_UNLINKED_PERSONAL_VPA_CAUTION`.

---

## 2. Source Independence Classification

`classify_source_independence` in `app/collectors/registries/public_reg_extractor.py` classifies every public hit along three axes using permitted search results only (no login-wall scraping or follower/like scoring):
- **Independence:** `self_published` (candidate org domain), `associated` (social platforms), `independent` (news/crowdfunding/third-party domains), `unknown`.
- **Specificity:** `specific` (registration IDs or year + coordinator), `descriptive` (dated or >= 80-char snippet), `generic`.
- **Reliability:** `moderate` (independent + specific), `weak` (associated/independent + descriptive/specific), `unassessed`.

In `risk_engine.py`, `campaign_proof` requires `independent_domain_count >= 1` (not solely self-published or generic social blurbs) to earn the lower `0.15` sub-risk; self-published/generic mentions alone remain `0.45`.

---

## 3. Caching & Execution Latency Optimisations

### A. SQLite / DynamoDB TTL Cache (`app/services/cache_manager.py`)
Reuses the configured storage backend (`SQLite` locally via `evidence_cache` table; `DynamoDB` on AWS via `cache:<key>` items) without adding Redis:

| Cache Scope | TTL | Invalidation & Safety Rule |
|---|---|---|
| `domain_intel` (`domain:<host>`) | **24 hours** (`86400s`) | Only caches `observed` outcomes; if a live re-fetch after expiry returns `unavailable`, live `UNAVAILABLE` status is preserved while attaching `stale_cache_available=True`. |
| `registry_darpan` (`darpan_v2:<pn>:<domain>`) | **24 hours** (`86400s`) | Only caches settled lookups (`observed`, `not_found`, `manual_review`), never timeouts/errors or `not_applicable`. |
| `tavily_discovery` (`discovery:<pa>:<pn>:<url>`) | **1 hour** (`3600s`) | Cache key includes `(pa, pn, supplied_campaign_url)`. |
| `web_crosslink` (`crosslink:<domain>:<pa>`) | **1 hour** (`3600s`) | Keyed per `(domain, pa)` so testing a different VPA against the same site always cross-checks live/cleanly. |

Every cached record preserves `original_retrieved_at` and prefixes `[Cached YYYY-MM-DD HH:MM UTC]` on its excerpt.

### B. Bounded Concurrency & Early Exit
- **`collector_runner.py`:** Runs `domain_intel`, `web_crosslink`, `adverse_search`, `ngodarpan_web_adapter`, and `psp_adapter` concurrently under `asyncio.Semaphore(5)` via `asyncio.gather` instead of running Darpan sequentially after the first four collectors.
- **`web_crosslink.py`:** Splits page crawling into **Phase 1** (`/`, `/donate`, `/give`) and **Phase 2** (`/support`, `/ways-to-give`, `/winter-drive`, `/contact`, `/about`). If Phase 1 matches the claimed QR VPA, Phase 2 is skipped.
