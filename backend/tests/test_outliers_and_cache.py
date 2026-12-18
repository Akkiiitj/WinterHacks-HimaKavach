from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import pytest

from app.collectors.psp_adapter import PspAdapter
from app.collectors.registries.public_reg_extractor import (
    classify_source_independence,
    extract_public_governance_and_campaign,
)
from app.collectors.web_crosslink import collect_web_crosslink
from app.config.settings import Settings
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.investigation import FundraiserClassification, ParsedUpiClaim
from app.providers.tavily_provider import SearchHit, SearchResultBatch
from app.services import collector_runner
from app.services.cache_manager import CacheManager
from app.services.collector_runner import _cached_domain_intel, run_all_collectors
from app.services.discovery import DiscoveryResult
from app.services.fundraiser_classifier import classify_fundraiser
from app.services.graph_engine import build_evidence_graph
from app.services.risk_engine import evaluate_risk


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _claim(pa: str, pn: str, tn: str | None = None, mc: str | None = None, url: str | None = None) -> ParsedUpiClaim:
    return ParsedUpiClaim(
        raw_uri=f"upi://pay?pa={pa}&pn={pn}",
        pa=pa.lower(),
        pn=pn,
        tn=tn,
        mc=mc,
        supplied_campaign_url=url,
        input_type="upi_uri",
    )


def test_fundraiser_classifier_six_categories_and_registration_claim():
    # 1. registered_ngo
    c_ngo = classify_fundraiser(_claim("help@sbi", "Hope Hands Foundation", mc="8398"))
    assert c_ngo.fundraiser_type == "registered_ngo"
    assert c_ngo.claims_formal_registration is True

    # 2. informal_community_group (no NGO registration claim)
    c_group = classify_fundraiser(_claim("rohan@okaxis", "Guwahati Student Blanket Group", tn="Blanket distribution"))
    assert c_group.fundraiser_type == "informal_community_group"
    assert c_group.claims_formal_registration is False

    # 3. individual_fundraiser (personal handle + individual name)
    c_ind = classify_fundraiser(_claim("ankit98@ybl", "Ankit Verma", tn="Personal contribution"))
    assert c_ind.fundraiser_type == "individual_fundraiser"
    assert c_ind.claims_formal_registration is False

    # 4. event_based_fundraiser
    c_evt = classify_fundraiser(_claim("drive2026@oksbi", "Christmas Night Feed", tn="Winter festive meal"))
    assert c_evt.fundraiser_type == "event_based_fundraiser"
    assert c_evt.claims_formal_registration is False

    # 5. emergency_fundraiser
    c_emg = classify_fundraiser(_claim("aid@ybl", "Assam Flood Relief", tn="Urgent medical and flood shelter"))
    assert c_emg.fundraiser_type == "emergency_fundraiser"
    assert c_emg.claims_formal_registration is False

    # 6. unknown
    c_unk = classify_fundraiser(_claim("x99@custombank", "Alpha One Two Three Four"))
    assert c_unk.fundraiser_type == "unknown"

    # Community group explicitly claiming 80G / Darpan flips claims_formal_registration=True and uses NGO rules
    c_claim_reg = classify_fundraiser(
        _claim("club80g@okaxis", "Campus Volunteer Group", tn="80G tax exemption & Darpan registered")
    )
    assert c_claim_reg.claims_formal_registration is True
    assert c_claim_reg.fundraiser_type == "registered_ngo"


def test_risk_coverage_excludes_not_applicable_checks_for_informal_group():
    claim = _claim("guwahati.group@okaxis", "Guwahati Student Blanket Group", tn="Blanket drive")
    classification = classify_fundraiser(claim)
    assert classification.fundraiser_type == "informal_community_group"

    # Case A: First-year supported informal group (no multi-year grassroots governance, no website -> both NOT_APPLICABLE)
    discovery = DiscoveryResult(
        status=EvidenceStatus.OBSERVED,
        candidate_domains=[],
        all_hits=[
            SearchHit(
                query="Guwahati Student Blanket Group",
                title="Student volunteers distribute winter blankets in Guwahati",
                url="https://assamtribune.com/guwahati-winter-drive-2026",
                domain="assamtribune.com",
                snippet="Guwahati Student Blanket Group collected via guwahati.group@okaxis in Dec 2026.",
                retrieved_at=_now(),
            ),
            SearchHit(
                query="Guwahati Student Blanket Group notice",
                title="Campus Blanket Drive Update",
                url="https://telegraphindia.com/campus-blanket-2026",
                domain="telegraphindia.com",
                snippet="Students distributed blankets across Guwahati shelters in December 2026.",
                retrieved_at=_now(),
            ),
        ],
        retrieved_at=_now(),
    )
    records = [
        EvidenceRecord(
            evidence_id="ev_darpan_na",
            collector="ngodarpan_web_adapter",
            signal_key="governance",
            status=EvidenceStatus.NOT_APPLICABLE,
            excerpt="NGO Darpan not applicable for informal group without NGO claim.",
            retrieved_at=_now(),
        ),
        EvidenceRecord(
            evidence_id="ev_pubreg_campaign",
            collector="public_reg_extractor",
            signal_key="campaign_proof",
            status=EvidenceStatus.OBSERVED,
            source_url="https://assamtribune.com/guwahati-winter-drive-2026",
            excerpt="Independent local news coverage from 2026.",
            retrieved_at=_now(),
            metadata={
                "hit_count": 2,
                "independent_domain_count": 2,
                "independent_domains": ["assamtribune.com", "telegraphindia.com"],
                "years_observed": [2026],
                "has_multi_year_history": False,
                "coordinators": [],
                "vpa_public_urls": ["https://assamtribune.com/guwahati-winter-drive-2026"],
            },
        ),
        EvidenceRecord(
            evidence_id="ev_adverse_clean",
            collector="adverse_search",
            signal_key="adverse_media",
            status=EvidenceStatus.OBSERVED,
            excerpt="No scam reports found.",
            retrieved_at=_now(),
            metadata={"is_clean": True},
        ),
    ]
    ctx = build_evidence_graph("inv_inf_a", claim, discovery, records).context
    assessment = evaluate_risk(claim, records, ctx, classification=classification)

    sig_map = {s.signal_key: s for s in assessment.signals}
    assert sig_map["governance"].status == EvidenceStatus.NOT_APPLICABLE
    assert sig_map["web_domain"].status == EvidenceStatus.NOT_APPLICABLE
    # Total applicable weight = 1.0 - 0.20 (governance) - 0.15 (web_domain) = 0.65
    # Assessed weights: public_entity_linkage(0.15) + payment_consistency(0.20) + campaign_proof(0.10) + adverse_media(0.10) = 0.55
    assert assessment.coverage_score == pytest.approx(0.55 / 0.65, abs=0.001)
    assert assessment.coverage_band == "high_coverage"
    assert assessment.hard_rule_triggered != "HR-2_INSUFFICIENT_EVIDENCE_GATE"

    # Case B: Multi-year community group with named coordinator promotes governance to OBSERVED grassroots history
    records_b = [
        records[0],
        records[1].model_copy(
            update={
                "metadata": {
                    "hit_count": 2,
                    "independent_domain_count": 2,
                    "independent_domains": ["assamtribune.com", "telegraphindia.com"],
                    "years_observed": [2024, 2025],
                    "has_multi_year_history": True,
                    "coordinators": ["Rohan Das"],
                    "vpa_public_urls": ["https://assamtribune.com/guwahati-winter-drive-2026"],
                }
            }
        ),
        records[2],
    ]
    ctx_b = build_evidence_graph("inv_inf_b", claim, discovery, records_b).context
    assessment_b = evaluate_risk(claim, records_b, ctx_b, classification=classification)
    sig_map_b = {s.signal_key: s for s in assessment_b.signals}
    assert sig_map_b["governance"].status == EvidenceStatus.OBSERVED
    assert sig_map_b["governance"].risk_score == pytest.approx(0.45)
    assert sig_map_b["web_domain"].status == EvidenceStatus.NOT_APPLICABLE
    assert assessment_b.coverage_score == pytest.approx(0.75 / 0.85, abs=0.001)

    # Case C: Truly sparse informal group (no public VPA mention, no campaign proof, only clean adverse) still triggers HR-2
    sparse_discovery = DiscoveryResult(status=EvidenceStatus.NOT_FOUND, candidate_domains=[], all_hits=[], retrieved_at=_now())
    sparse_records = [
        EvidenceRecord(
            evidence_id="ev_darpan_na",
            collector="ngodarpan_web_adapter",
            signal_key="governance",
            status=EvidenceStatus.NOT_APPLICABLE,
            retrieved_at=_now(),
        ),
        EvidenceRecord(
            evidence_id="ev_adverse_clean",
            collector="adverse_search",
            signal_key="adverse_media",
            status=EvidenceStatus.OBSERVED,
            retrieved_at=_now(),
            metadata={"is_clean": True},
        ),
    ]
    sparse_ctx = build_evidence_graph("inv_inf_c", claim, sparse_discovery, sparse_records).context
    sparse_assessment = evaluate_risk(claim, sparse_records, sparse_ctx, classification=classification)
    # Campaign proof (NOT_FOUND, 0.10) + Adverse media (OBSERVED, 0.10) = 0.20 out of 0.65 applicable
    assert sparse_assessment.coverage_score == pytest.approx(0.20 / 0.65, abs=0.001)
    assert sparse_assessment.hard_rule_triggered == "HR-2_INSUFFICIENT_EVIDENCE_GATE"
    assert sparse_assessment.risk_band == "insufficient_evidence"


def test_source_independence_and_repeated_organizer_posts_do_not_inflate_proof():
    cand = ["wintergroup.org"]
    hits = [
        SearchHit(
            query="q",
            title="Our 2024 Blanket Drive",
            url="https://wintergroup.org/post-1",
            domain="wintergroup.org",
            snippet="We distributed 300 blankets in 2024 (coordinator: Meera Sen).",
            retrieved_at=_now(),
        ),
        SearchHit(
            query="q",
            title="Winter Group on Instagram",
            url="https://instagram.com/wintergroup",
            domain="instagram.com",
            snippet="Great work! Supporting winter blankets since 2024.",
            retrieved_at=_now(),
        ),
        SearchHit(
            query="q",
            title="Awesome work!",
            url="https://randomblog.org/short",
            domain="randomblog.org",
            snippet="Great work!",
            retrieved_at=_now(),
        ),
    ]

    ind_self, spec_self, rel_self = classify_source_independence(hits[0], cand)
    assert ind_self == "self_published"
    assert spec_self == "specific"
    assert rel_self == "unassessed"

    ind_soc, spec_soc, rel_soc = classify_source_independence(hits[1], cand)
    assert ind_soc == "associated"
    assert rel_soc == "weak"

    ind_gen, spec_gen, rel_gen = classify_source_independence(hits[2], cand)
    assert ind_gen == "independent"
    assert spec_gen == "generic"
    assert rel_gen == "unassessed"

    _, camp_records = extract_public_governance_and_campaign(
        hits, [], "winter@oksbi", candidate_domains=cand
    )
    assert len(camp_records) == 1
    meta = camp_records[0].metadata
    assert meta["independent_domain_count"] == 0
    assert meta["has_multi_year_history"] is True

    # Because independent_domain_count == 0, multi-year self/generic claims get 0.45 (not 0.15) on campaign_proof
    claim = _claim("winter@oksbi", "Winter Volunteer Group")
    cls = classify_fundraiser(claim)
    disc = DiscoveryResult(status=EvidenceStatus.OBSERVED, candidate_domains=cand, all_hits=hits, retrieved_at=_now())
    ctx = build_evidence_graph("inv_indep", claim, disc, camp_records).context
    assert ctx["independent_domain_count"] == 0
    assessment = evaluate_risk(claim, camp_records, ctx, classification=cls)
    camp_sig = next(s for s in assessment.signals if s.signal_key == "campaign_proof")
    assert camp_sig.risk_score == pytest.approx(0.45)


@pytest.mark.asyncio
async def test_cache_manager_ttl_expiration_and_stale_domain_intel_fallback(tmp_path, monkeypatch):
    db_path = str(tmp_path / "cache_test.db")
    settings = Settings(sqlite_db_path=db_path, tavily_api_key="test-key")
    cache = CacheManager(settings)

    now = _now()
    sample_outcome = CollectorOutcome(
        collector="domain_intel",
        status=EvidenceStatus.OBSERVED,
        duration_ms=250.0,
        source_count=1,
        records=[
            EvidenceRecord(
                evidence_id="ev_domain_intel",
                collector="domain_intel",
                signal_key="web_domain",
                status=EvidenceStatus.OBSERVED,
                source_url="https://example.org",
                excerpt="Age 1500 days, TLS valid",
                retrieved_at=now,
                metadata={"domain": "example.org", "domain_age_days": 1500, "tls_valid": True},
            )
        ],
    )

    calls = 0

    async def fake_collect_domain_intel(domains, _settings):
        nonlocal calls
        calls += 1
        return sample_outcome

    monkeypatch.setattr(collector_runner, "collect_domain_intel", fake_collect_domain_intel)

    # First call: miss -> live fetch + write cache
    out1 = await _cached_domain_intel(["example.org"], settings, cache)
    assert calls == 1
    assert out1.status == EvidenceStatus.OBSERVED

    # Second call: cache hit -> zero live calls, cached metadata & excerpt prefix attached
    out2 = await _cached_domain_intel(["example.org"], settings, cache)
    assert calls == 1
    assert out2.records[0].metadata["cached"] is True
    assert "[Cached" in (out2.records[0].excerpt or "")

    # Force expiry in SQLite and verify live failure preserves UNAVAILABLE + attaches stale reference
    expired_entry, is_exp = cache.get("domain:example.org")
    assert expired_entry is not None and is_exp is False
    past = (now - timedelta(hours=48)).isoformat()
    expired_entry.expires_at = datetime.fromisoformat(past)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE evidence_cache SET expires_at = ?, entry_json = ? WHERE cache_key = ?",
            (past, expired_entry.model_dump_json(), "domain:example.org"),
        )
        conn.commit()

    _, is_exp_after = cache.get("domain:example.org")
    assert is_exp_after is True

    async def failing_domain_intel(domains, _settings):
        return CollectorOutcome(
            collector="domain_intel",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=100.0,
            error="WHOIS timeout",
            records=[
                EvidenceRecord(
                    evidence_id="ev_domain_unavail",
                    collector="domain_intel",
                    signal_key="web_domain",
                    status=EvidenceStatus.UNAVAILABLE,
                    source_url="https://example.org",
                    excerpt="WHOIS timeout",
                    retrieved_at=_now(),
                )
            ],
        )

    monkeypatch.setattr(collector_runner, "collect_domain_intel", failing_domain_intel)
    out3 = await _cached_domain_intel(["example.org"], settings, cache)
    assert out3.status == EvidenceStatus.UNAVAILABLE
    assert out3.records[0].metadata["stale_cache_available"] is True
    assert "stale_cache_retrieved_at" in out3.records[0].metadata


@pytest.mark.asyncio
async def test_run_all_collectors_skips_darpan_for_informal_and_runs_for_ngo(tmp_path):
    class FakeTavily:
        def __init__(self):
            self.queries: list[str] = []

        async def search(self, query: str, max_results: int = 5) -> SearchResultBatch:
            self.queries.append(query)
            return SearchResultBatch(status=EvidenceStatus.NOT_FOUND, hits=[])

    settings = Settings(sqlite_db_path=str(tmp_path / "runner.db"), tavily_api_key="test-key")
    cache = CacheManager(settings)
    discovery = DiscoveryResult(status=EvidenceStatus.NOT_FOUND, candidate_domains=[], all_hits=[], retrieved_at=_now())

    # Informal community group -> Darpan NOT_APPLICABLE without any Darpan Tavily query
    tavily_inf = FakeTavily()
    claim_inf = _claim("group@okaxis", "Guwahati Student Blanket Group")
    cls_inf = classify_fundraiser(claim_inf)
    outcomes_inf, records_inf = await run_all_collectors(
        claim_inf, discovery, settings, tavily_inf, PspAdapter(), classification=cls_inf, cache=cache
    )
    reg_inf = next(o for o in outcomes_inf if o.collector == "registry_adapter")
    assert reg_inf.status == EvidenceStatus.NOT_APPLICABLE
    assert not any("darpan" in q.lower() for q in tavily_inf.queries)
    assert any(r.collector == "ngodarpan_web_adapter" and r.status == EvidenceStatus.NOT_APPLICABLE for r in records_inf)

    # Registered NGO -> Darpan Tavily query runs concurrently
    tavily_ngo = FakeTavily()
    claim_ngo = _claim("help@sbi", "Hope Hands Foundation", mc="8398")
    cls_ngo = classify_fundraiser(claim_ngo)
    await run_all_collectors(
        claim_ngo, discovery, settings, tavily_ngo, PspAdapter(), classification=cls_ngo, cache=cache
    )
    assert any("darpan" in q.lower() for q in tavily_ngo.queries)


@pytest.mark.asyncio
async def test_web_crosslink_early_exit_skips_secondary_paths(monkeypatch):
    fetched_urls: list[str] = []

    async def fake_robots(base_url: str, paths: list[str]) -> dict[str, bool]:
        return {p: True for p in paths}

    async def fake_fetch_html(url: str, timeout: float = 6.0, max_bytes: int = 2_000_000):
        fetched_urls.append(url)
        if url.endswith("/donate"):
            return (
                200,
                "<html><body><h1>Donate</h1><p>Official UPI ID: donations@hopehands</p></body></html>",
                None,
            )
        return (200, "<html><body><p>Welcome to Hope Hands Foundation homepage text.</p></body></html>", None)

    monkeypatch.setattr("app.collectors.web_crosslink.check_robots_allowed", fake_robots)
    monkeypatch.setattr("app.collectors.web_crosslink.safe_fetch_html", fake_fetch_html)

    settings = Settings(max_pages_per_domain=8)
    outcome = await collect_web_crosslink(["hopehands.org"], "donations@hopehands", settings)

    assert outcome.status == EvidenceStatus.OBSERVED
    assert "https://hopehands.org/donate" in fetched_urls
    # Secondary paths must NOT be fetched once primary phase matches claimed_vpa
    assert not any(
        url.endswith(p) for url in fetched_urls for p in ("/contact", "/about", "/winter-drive", "/support")
    )


@pytest.mark.asyncio
async def test_darpan_query2_published_id_web_provenance_and_strict_matching():
    from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records

    queries_seen: list[str] = []

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5) -> SearchResultBatch:
            queries_seen.append(query)
            if query.startswith("site:ngodarpan.gov.in"):
                return SearchResultBatch(status=EvidenceStatus.NOT_FOUND, hits=[])
            return SearchResultBatch(
                status=EvidenceStatus.OBSERVED,
                hits=[
                    # 1. Self-published on NGO's own site with valid Darpan ID
                    SearchHit(
                        query=query,
                        title="Legal Status - HelpAge India",
                        url="https://www.helpageindia.org/legal-status",
                        domain="helpageindia.org",
                        snippet="HelpAge India is registered under NGO Darpan Unique ID DL/2009/0000187.",
                        retrieved_at=_now(),
                    ),
                    # 2. Independent third-party directory with valid Darpan ID
                    SearchHit(
                        query=query,
                        title="HelpAge India Profile - GuideStar India",
                        url="https://guidestarindia.org/Summary.aspx?CCReg=123",
                        domain="guidestarindia.org",
                        snippet="HelpAge India Unique ID: DL/2009/0000187 (12A/80G verified).",
                        retrieved_at=_now(),
                    ),
                    # 3. Matches org name but NO valid Darpan ID -> MUST be ignored in Query 2
                    SearchHit(
                        query=query,
                        title="HelpAge India Annual Review",
                        url="https://news.example/helpage",
                        domain="news.example",
                        snippet="HelpAge India discussed NGO Darpan policy updates.",
                        retrieved_at=_now(),
                    ),
                    # 4. Has Darpan ID but wrong org -> MUST be ignored
                    SearchHit(
                        query=query,
                        title="Other Charity Profile",
                        url="https://otherdir.example/org",
                        domain="otherdir.example",
                        snippet="Other Charity Unique ID MH/2020/0999999 helping senior citizens in India.",
                        retrieved_at=_now(),
                    ),
                ],
            )

    status, records, err = await fetch_darpan_web_records(
        "HelpAge India",
        [],
        FakeTavily(),
        candidate_domains=["helpageindia.org"],
    )
    assert err is None
    assert status == EvidenceStatus.OBSERVED
    assert len(queries_seen) == 2
    assert queries_seen[0] == 'site:ngodarpan.gov.in "HelpAge India"'
    assert queries_seen[1] == '"HelpAge India" "NGO Darpan" OR "Unique ID"'
    assert len(records) == 2

    self_rec = next(r for r in records if r.metadata["source_independence"] == "self_published")
    indep_rec = next(r for r in records if r.metadata["source_independence"] == "independent")
    assert self_rec.metadata["source_type"] == "published_darpan_id_web"
    assert indep_rec.metadata["source_type"] == "published_darpan_id_web"
    assert self_rec.metadata["darpan_ids"] == ["DL/2009/0000187"]
    assert indep_rec.metadata["darpan_ids"] == ["DL/2009/0000187"]
    assert "not live portal verified" in (self_rec.excerpt or "").lower()
    assert "not live portal verified" in (indep_rec.excerpt or "").lower()
    assert self_rec.confidence < indep_rec.confidence < 0.78


@pytest.mark.asyncio
async def test_darpan_concatenated_qr_pn_queries_clean_token_not_mashed_string():
    from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records

    queries_seen: list[str] = []

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5) -> SearchResultBatch:
            queries_seen.append(query)
            if query == 'site:ngodarpan.gov.in "aadarana"':
                return SearchResultBatch(
                    status=EvidenceStatus.OBSERVED,
                    hits=[
                        SearchHit(
                            query=query,
                            title="AADARANA — NGO Darpan",
                            url="https://ngodarpan.gov.in/aadarana",
                            domain="ngodarpan.gov.in",
                            snippet="Unique ID AP/2019/0234567",
                            retrieved_at=_now(),
                        )
                    ],
                )
            return SearchResultBatch(status=EvidenceStatus.NOT_FOUND, hits=[])

    status, records, _ = await fetch_darpan_web_records(
        "AADARANATHEHOMEFORORPHANEDNEEDYST",
        [],
        FakeTavily(),
    )
    assert status == EvidenceStatus.OBSERVED
    assert queries_seen == ['site:ngodarpan.gov.in "aadarana"']
    assert all("AADARANATHEHOMEFORORPHANEDNEEDYST" not in q for q in queries_seen)
    assert records[0].metadata["source_type"] == "ngodarpan_gov_in"
    assert records[0].metadata["source_independence"] == "independent"
    assert records[0].metadata["darpan_ids"] == ["AP/2019/0234567"]


@pytest.mark.asyncio
async def test_darpan_informal_appeal_skips_tavily_and_cache_and_repeat_ngo_uses_v2_cache(tmp_path):
    db_path = str(tmp_path / "darpan_cache.db")
    settings = Settings(sqlite_db_path=db_path, tavily_api_key="test-key")
    cache = CacheManager(settings)
    discovery = DiscoveryResult(status=EvidenceStatus.NOT_FOUND, candidate_domains=["helpageindia.org"], all_hits=[], retrieved_at=_now())

    class CountingTavily:
        def __init__(self):
            self.queries: list[str] = []

        async def search(self, query: str, max_results: int = 5) -> SearchResultBatch:
            self.queries.append(query)
            if query.startswith("site:ngodarpan.gov.in"):
                return SearchResultBatch(status=EvidenceStatus.NOT_FOUND, hits=[])
            return SearchResultBatch(
                status=EvidenceStatus.OBSERVED,
                hits=[
                    SearchHit(
                        query=query,
                        title="HelpAge India - GuideStar India",
                        url="https://guidestarindia.org/helpage",
                        domain="guidestarindia.org",
                        snippet="HelpAge India Unique ID DL/2009/0000187",
                        retrieved_at=_now(),
                    )
                ],
            )

    # 3. Informal appeal: 0 ms not_applicable, 0 Tavily calls, 0 cache writes
    tavily_inf = CountingTavily()
    claim_inf = _claim("rahul@okaxis", "Christmas Blanket Drive", tn="Student volunteers winter drive")
    cls_inf = classify_fundraiser(claim_inf)
    outcomes_inf, _ = await run_all_collectors(
        claim_inf,
        DiscoveryResult(status=EvidenceStatus.NOT_FOUND, candidate_domains=[], all_hits=[], retrieved_at=_now()),
        settings,
        tavily_inf,
        PspAdapter(),
        classification=cls_inf,
        cache=cache,
    )
    reg_inf = next(o for o in outcomes_inf if o.collector == "registry_adapter")
    assert reg_inf.status == EvidenceStatus.NOT_APPLICABLE
    assert not any("darpan" in q.lower() or "unique id" in q.lower() for q in tavily_inf.queries)
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT cache_key FROM evidence_cache WHERE cache_key LIKE 'darpan%'").fetchall()
    assert rows == []

    # Seed legacy darpan: key to verify darpan_v2: bypasses stale v1 cache
    cache.set(
        cache_key="darpan:helpage india:helpageindia.org",
        evidence_type="registry_darpan",
        source="ngodarpan.gov.in",
        original_retrieved_at=_now(),
        status="not_found",
        evidence_id="ev_darpan_old",
        payload={"records": []},
    )

    # 4. Repeat run on HelpAge India: first run queries Tavily and writes darpan_v2; second run hits cache with [Cached ...]
    tavily_ngo = CountingTavily()
    claim_ngo = _claim("donate@helpageindia", "HelpAge India", mc="8398")
    cls_ngo = classify_fundraiser(claim_ngo)

    outcomes_1, records_1 = await run_all_collectors(
        claim_ngo, discovery, settings, tavily_ngo, PspAdapter(), classification=cls_ngo, cache=cache
    )
    darpan_queries_1 = [q for q in tavily_ngo.queries if "darpan" in q.lower() or "unique id" in q.lower()]
    assert len(darpan_queries_1) == 2
    rec_1 = next(r for r in records_1 if r.collector == "ngodarpan_web_adapter")
    assert rec_1.metadata["source_type"] == "published_darpan_id_web"
    assert "[Cached" not in (rec_1.excerpt or "")

    tavily_ngo.queries.clear()
    outcomes_2, records_2 = await run_all_collectors(
        claim_ngo, discovery, settings, tavily_ngo, PspAdapter(), classification=cls_ngo, cache=cache
    )
    darpan_queries_2 = [q for q in tavily_ngo.queries if "darpan" in q.lower() or "unique id" in q.lower()]
    assert darpan_queries_2 == []
    rec_2 = next(r for r in records_2 if r.collector == "ngodarpan_web_adapter")
    assert rec_2.metadata["cached"] is True
    assert "[Cached " in (rec_2.excerpt or "")
    assert "UTC]" in (rec_2.excerpt or "")
