from datetime import datetime, timezone
from fastapi.testclient import TestClient
import pytest

from app.collectors.http_safety import SsrfBlockedError, assert_public_host
from app.collectors.psp_adapter import PspAdapter
from app.config.settings import Settings
from app.main import app
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.models.graph import EvidenceGraphPayload, GraphEdge, GraphNode
from app.models.investigation import ParsedUpiClaim
from app.providers.tavily_provider import SearchHit
from app.repositories.sqlite_repository import SqliteInvestigationRepository
from app.services.discovery import DiscoveryResult
from app.services.explanation_service import generate_validated_explanation
from app.services.explanation_validator import validate_explanation_draft
from app.services.graph_engine import build_evidence_graph
from app.services.identity_matcher import match_names, normalize_for_comparison
from app.services.qr_extractor import QrExtractionError, parse_upi_uri
from app.services.risk_engine import evaluate_risk


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_qr_uri_parsing_and_validation():
    claim = parse_upi_uri("upi://pay?pa=NGOHelp@SBI&pn=Hope%20Hands%20Trust&am=500&tn=Winter%20Blankets&mc=8398")
    assert claim.pa == "ngohELp@sbi".lower()
    assert claim.pn == "Hope Hands Trust"
    assert claim.am == "500"
    assert claim.tn == "Winter Blankets"
    assert claim.mc == "8398"

    with pytest.raises(QrExtractionError):
        parse_upi_uri("https://not-a-upi-link.example")

    with pytest.raises(QrExtractionError):
        parse_upi_uri("upi://pay?pn=MissingPa")


def test_ssrf_blocks_private_and_metadata_ips():
    for bad in ("127.0.0.1", "localhost", "169.254.169.254", "10.0.0.5"):
        with pytest.raises(SsrfBlockedError):
            assert_public_host(bad)


def test_identity_matcher_initials_and_suffix_stripping():
    assert normalize_for_comparison("Hope Hands Charitable Trust") == "hope hands"
    m = match_names("S K Iyer", "Suresh Kumar Iyer")
    assert m.is_strong_match
    assert m.match_method == "initial_expansion+surname_match"


def test_established_ngo_matching_vpa_keeps_psp_unavailable():
    claim = parse_upi_uri("upi://pay?pa=donations@hopehands&pn=Hope%20Hands%20Foundation&mc=8398")
    discovery = DiscoveryResult(
        status=EvidenceStatus.OBSERVED,
        candidate_domains=["hopehands.org"],
        all_hits=[
            SearchHit(query="q", title="Hope Hands Foundation", url="https://hopehands.org", domain="hopehands.org", snippet="Official NGO", retrieved_at=_now()),
            SearchHit(query="q", title="Hope Hands Darpan", url="https://ngodarpan.gov.in/test", domain="ngodarpan.gov.in", snippet="DL/2018/0194821", retrieved_at=_now()),
        ],
        retrieved_at=_now(),
    )
    records = [
        EvidenceRecord(
            evidence_id="ev_domain_intel",
            collector="domain_intel",
            signal_key="web_domain",
            status=EvidenceStatus.OBSERVED,
            source_url="https://hopehands.org",
            excerpt="Age 1200 days, TLS valid",
            retrieved_at=_now(),
            metadata={"domain": "hopehands.org", "domain_age_days": 1200, "tls_valid": True},
        ),
        EvidenceRecord(
            evidence_id="ev_crosslink_summary",
            collector="web_crosslink",
            signal_key="payment_consistency",
            status=EvidenceStatus.OBSERVED,
            source_url="https://hopehands.org/donate",
            excerpt="UPI: donations@hopehands",
            retrieved_at=_now(),
            metadata={
                "domain": "hopehands.org",
                "site_vpas": ["donations@hopehands"],
                "vpa_match": True,
                "darpan_ids": ["DL/2018/0194821"],
                "tax_mentions": ["80G"],
                "people": ["Asha Nair"],
            },
        ),
        EvidenceRecord(
            evidence_id="ev_darpan_0",
            collector="ngodarpan_web_adapter",
            signal_key="governance",
            status=EvidenceStatus.OBSERVED,
            source_url="https://ngodarpan.gov.in/test",
            excerpt="Hope Hands Foundation DL/2018/0194821",
            retrieved_at=_now(),
            metadata={"darpan_ids": ["DL/2018/0194821"], "office_bearers": ["Asha Nair"], "title": "Hope Hands Foundation"},
        ),
        EvidenceRecord(
            evidence_id="ev_campaign_history",
            collector="public_reg_extractor",
            signal_key="campaign_proof",
            status=EvidenceStatus.OBSERVED,
            source_url="https://hopehands.org",
            excerpt="Multi-year activity",
            retrieved_at=_now(),
            metadata={"hit_count": 3, "has_multi_year_history": True, "coordinators": ["Asha Nair"], "vpa_public_urls": ["https://hopehands.org/donate"]},
        ),
        EvidenceRecord(
            evidence_id="ev_adverse_clean",
            collector="adverse_search",
            signal_key="adverse_media",
            status=EvidenceStatus.OBSERVED,
            excerpt="Clean search",
            retrieved_at=_now(),
            metadata={"is_clean": True},
        ),
        EvidenceRecord(
            evidence_id="ev_psp_unavailable",
            collector="psp_adapter",
            signal_key="psp_bank_kyc",
            status=EvidenceStatus.UNAVAILABLE,
            excerpt="Unavailable in V1",
            retrieved_at=_now(),
        ),
    ]
    g = build_evidence_graph("inv_1", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert risk.risk_band == "lower_observed_risk"
    assert risk.coverage_score == pytest.approx(0.90)  # PSP 0.10 unavailable in V1
    assert risk.coverage_band == "high_coverage"


def test_grassroots_personal_vpa_not_auto_fraud():
    claim = parse_upi_uri(
        "upi://pay?pa=suresh.iyer@okicici&pn=Kengeri%20Winter%20Blanket%20Run&mc=0000",
        user_observed_screen_text="S K IYER",
    )
    discovery = DiscoveryResult(
        status=EvidenceStatus.OBSERVED,
        social_urls=["https://facebook.com/kengeriblankets"],
        all_hits=[
            SearchHit(query="q", title="Kengeri Winter Blanket Run 2023", url="https://facebook.com/kengeriblankets", domain="facebook.com", snippet="Coordinator Suresh Kumar Iyer suresh.iyer@okicici", retrieved_at=_now()),
            SearchHit(query="q", title="Kengeri Winter Blanket Run", url="https://instagram.com/kengeriblankets", domain="instagram.com", snippet="2024 drive", retrieved_at=_now()),
        ],
        retrieved_at=_now(),
    )
    records = [
        EvidenceRecord(evidence_id="ev_domain_missing", collector="domain_intel", signal_key="web_domain", status=EvidenceStatus.MISSING, excerpt="No website", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_darpan_not_found", collector="ngodarpan_web_adapter", signal_key="governance", status=EvidenceStatus.NOT_FOUND, excerpt="Not found", retrieved_at=_now()),
        EvidenceRecord(
            evidence_id="ev_campaign_history",
            collector="public_reg_extractor",
            signal_key="campaign_proof",
            status=EvidenceStatus.OBSERVED,
            source_url="https://facebook.com/kengeriblankets",
            excerpt="2023-2024 winter drives",
            retrieved_at=_now(),
            metadata={"hit_count": 2, "has_multi_year_history": True, "coordinators": ["Suresh Kumar Iyer"], "vpa_public_urls": ["https://facebook.com/kengeriblankets"]},
        ),
        EvidenceRecord(evidence_id="ev_adverse_clean", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.OBSERVED, excerpt="Clean", retrieved_at=_now(), metadata={"is_clean": True}),
    ]
    g = build_evidence_graph("inv_2", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert risk.risk_band == "caution"
    assert risk.manual_review_required is True
    assert any(e.relation == "MATCHES_IDENTITY" and e.status == "inferred" for e in g.payload.edges)


def test_no_website_no_darpan_triggers_insufficient_evidence_gate():
    claim = parse_upi_uri("upi://pay?pa=localgroup@ybl&pn=Local%20Shelter%20Group")
    discovery = DiscoveryResult(status=EvidenceStatus.NOT_FOUND, retrieved_at=_now())
    records = [
        EvidenceRecord(evidence_id="ev_domain_missing", collector="domain_intel", signal_key="web_domain", status=EvidenceStatus.MISSING, excerpt="No website", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_darpan_not_found", collector="ngodarpan_web_adapter", signal_key="governance", status=EvidenceStatus.NOT_FOUND, excerpt="Not found", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_campaign_not_found", collector="discovery", signal_key="campaign_proof", status=EvidenceStatus.NOT_FOUND, excerpt="No public posts", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_adverse_clean", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.OBSERVED, excerpt="Clean", retrieved_at=_now(), metadata={"is_clean": True}),
    ]
    g = build_evidence_graph("inv_3", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert risk.coverage_score < 0.40
    assert risk.coverage_band == "insufficient_evidence"
    assert risk.risk_band == "insufficient_evidence"
    assert risk.hard_rule_triggered == "HR-2_INSUFFICIENT_EVIDENCE_GATE"


def test_fresh_lookalike_site_cannot_self_authenticate():
    claim = parse_upi_uri("upi://pay?pa=scam@ybl&pn=ColdWave%20Relief", supplied_campaign_url="https://coldwave-2026.in")
    discovery = DiscoveryResult(status=EvidenceStatus.OBSERVED, candidate_domains=["coldwave-2026.in"], retrieved_at=_now())
    records = [
        EvidenceRecord(
            evidence_id="ev_domain_intel",
            collector="domain_intel",
            signal_key="web_domain",
            status=EvidenceStatus.OBSERVED,
            source_url="https://coldwave-2026.in",
            excerpt="Registered 4 days ago",
            retrieved_at=_now(),
            metadata={"domain": "coldwave-2026.in", "domain_age_days": 4, "tls_valid": True},
        ),
        EvidenceRecord(
            evidence_id="ev_crosslink_summary",
            collector="web_crosslink",
            signal_key="payment_consistency",
            status=EvidenceStatus.OBSERVED,
            source_url="https://coldwave-2026.in/donate",
            excerpt="UPI: scam@ybl",
            retrieved_at=_now(),
            metadata={"domain": "coldwave-2026.in", "site_vpas": ["scam@ybl"], "vpa_match": True},
        ),
        EvidenceRecord(evidence_id="ev_darpan_not_found", collector="ngodarpan_web_adapter", signal_key="governance", status=EvidenceStatus.NOT_FOUND, excerpt="Not found", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_campaign_not_found", collector="discovery", signal_key="campaign_proof", status=EvidenceStatus.NOT_FOUND, excerpt="None", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_adverse_clean", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.OBSERVED, excerpt="Clean", retrieved_at=_now(), metadata={"is_clean": True}),
    ]
    g = build_evidence_graph("inv_4", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert g.context["is_domain_corroborated"] is False
    assert risk.risk_band == "high_risk"
    assert any(e.relation == "COLLECTS_VIA" and e.status == "manual_review" for e in g.payload.edges)


def test_verified_domain_vpa_contradiction_triggers_hard_rule_1():
    claim = parse_upi_uri("upi://pay?pa=impersonator@ybl&pn=Hope%20Hands%20Foundation", supplied_campaign_url="https://hopehands.org")
    discovery = DiscoveryResult(status=EvidenceStatus.OBSERVED, candidate_domains=["hopehands.org"], retrieved_at=_now())
    records = [
        EvidenceRecord(
            evidence_id="ev_domain_intel",
            collector="domain_intel",
            signal_key="web_domain",
            status=EvidenceStatus.OBSERVED,
            source_url="https://hopehands.org",
            excerpt="Registered 900 days ago",
            retrieved_at=_now(),
            metadata={"domain": "hopehands.org", "domain_age_days": 900, "tls_valid": True},
        ),
        EvidenceRecord(
            evidence_id="ev_crosslink_summary",
            collector="web_crosslink",
            signal_key="payment_consistency",
            status=EvidenceStatus.OBSERVED,
            source_url="https://hopehands.org/donate",
            excerpt="Official UPI: official@sbi",
            retrieved_at=_now(),
            metadata={"domain": "hopehands.org", "site_vpas": ["official@sbi"], "vpa_match": False},
        ),
        EvidenceRecord(evidence_id="ev_adverse_clean", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.OBSERVED, excerpt="Clean", retrieved_at=_now(), metadata={"is_clean": True}),
    ]
    g = build_evidence_graph("inv_5", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert risk.hard_rule_triggered == "HR-1_VERIFIED_DOMAIN_VPA_CONTRADICTION"
    assert risk.risk_band == "high_risk"
    assert any(e.status == "contradictory" for e in g.payload.edges)


def test_unavailable_services_are_never_treated_as_clean():
    claim = parse_upi_uri("upi://pay?pa=test@ybl&pn=Test%20Org")
    discovery = DiscoveryResult(status=EvidenceStatus.UNAVAILABLE, error="TAVILY_API_KEY missing", retrieved_at=_now())
    records = [
        EvidenceRecord(evidence_id="ev_domain_missing", collector="domain_intel", signal_key="web_domain", status=EvidenceStatus.MISSING, excerpt="No website", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_darpan_unavail", collector="ngodarpan_web_adapter", signal_key="governance", status=EvidenceStatus.UNAVAILABLE, excerpt="Unavailable", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_adverse_unavail", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.UNAVAILABLE, excerpt="Unavailable", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_discovery_unavail", collector="discovery", signal_key="campaign_proof", status=EvidenceStatus.UNAVAILABLE, excerpt="Unavailable", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_psp_unavailable", collector="psp_adapter", signal_key="psp_bank_kyc", status=EvidenceStatus.UNAVAILABLE, excerpt="Unavailable", retrieved_at=_now()),
    ]
    g = build_evidence_graph("inv_6", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert risk.coverage_score == 0.0
    assert risk.risk_score is None
    assert risk.risk_band == "insufficient_evidence"


def test_explanation_validator_rejects_hallucinated_edge_id_and_contradiction():
    graph = EvidenceGraphPayload(
        nodes=[
            GraphNode(node_id="claim:1", type="campaign_claim", label="Test"),
            GraphNode(node_id="upi:help@ybl", type="payment_handle", label="help@ybl"),
        ],
        edges=[
            GraphEdge(
                edge_id="e_101",
                source="claim:1",
                target="upi:help@ybl",
                relation="REQUESTS_PAYMENT",
                status="unavailable",
                collector="psp_adapter",
                excerpt="Unavailable in V1",
                retrieved_at=_now(),
            )
        ],
    )
    claim = parse_upi_uri("upi://pay?pa=help@ybl&pn=Test")
    risk = evaluate_risk(claim, [], {
        "discovery_status": EvidenceStatus.UNAVAILABLE,
        "people_count": 0,
        "best_org_sim": 0.0,
        "best_person_sim": 0.0,
        "public_title_sim": 0.0,
        "has_darpan_verified": False,
        "has_tax_mentions": False,
        "has_multi_year_history": False,
        "is_domain_corroborated": False,
        "vpa_on_site": False,
        "site_vpas": [],
        "vpa_public_urls": [],
        "domain_age_days": None,
        "tls_valid": False,
        "hit_count": 0,
        "credible_adverse": False,
        "unverified_adverse": False,
    })

    bad_draft = {
        "summary_banner": "Guaranteed safe charity",
        "bullets": [
            {"text": "Verified at https://invented.example [e_999]", "cited_edge_ids": ["e_999"]},
        ],
        "next_steps": ["Donate now"],
    }
    validated, errs = validate_explanation_draft(bad_draft, graph, risk, "help@ybl")
    assert validated is None
    assert len(errs) >= 3

    class FakeBadBedrock:
        settings = Settings(enable_bedrock_explainer=True)

        def generate_grounded_explanation(self, payload):
            return bad_draft

    res = generate_validated_explanation(FakeBadBedrock(), claim, [], [], graph, risk)
    assert res.mode == "deterministic_fallback"
    assert len(res.validation_errors) >= 1


def test_qr_image_encode_and_decode_roundtrip():
    import io
    from PIL import Image
    import zxingcpp
    from app.services.qr_extractor import decode_qr_bytes

    uri = "upi://pay?pa=winterrelief@sbi&pn=Winter%20Relief%20Trust&am=250"
    barcode = zxingcpp.create_barcode(uri, zxingcpp.BarcodeFormat.QRCode)
    img_arr = barcode.to_image(scale=6)
    pil_img = Image.fromarray(img_arr)
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")

    decoded = decode_qr_bytes(buf.getvalue(), Settings())
    assert decoded == uri


def test_credible_adverse_vs_unverified_allegation():
    claim = parse_upi_uri("upi://pay?pa=appeal@ybl&pn=Winter%20Appeal")
    discovery = DiscoveryResult(status=EvidenceStatus.OBSERVED, retrieved_at=_now())

    unverified_records = [
        EvidenceRecord(
            evidence_id="ev_adverse_0",
            collector="adverse_search",
            signal_key="adverse_media",
            status=EvidenceStatus.MANUAL_REVIEW,
            source_url="https://random-forum.example/post",
            excerpt="User complaint thread",
            retrieved_at=_now(),
            metadata={"title": "Forum post", "is_credible_source": False},
        )
    ]
    g_unv = build_evidence_graph("inv_adv1", claim, discovery, unverified_records)
    r_unv = evaluate_risk(claim, unverified_records, g_unv.context)
    assert r_unv.manual_review_required is True
    adverse_sig = next(s for s in r_unv.signals if s.signal_key == "adverse_media")
    assert adverse_sig.status == EvidenceStatus.MANUAL_REVIEW
    assert adverse_sig.risk_score == 0.50

    credible_records = [
        EvidenceRecord(
            evidence_id="ev_adverse_0",
            collector="adverse_search",
            signal_key="adverse_media",
            status=EvidenceStatus.OBSERVED,
            source_url="https://police.gov.in/notice",
            excerpt="Official cybercrime advisory",
            retrieved_at=_now(),
            metadata={"title": "Cybercrime notice", "is_credible_source": True},
        )
    ]
    g_cred = build_evidence_graph("inv_adv2", claim, discovery, credible_records)
    r_cred = evaluate_risk(claim, credible_records, g_cred.context)
    adverse_cred_sig = next(s for s in r_cred.signals if s.signal_key == "adverse_media")
    assert adverse_cred_sig.risk_score == 1.0


@pytest.mark.asyncio
async def test_darpan_adapter_rejects_unrelated_rbi_pdf():
    from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records

    fake_pdf_hit = SearchHit(
        query="q",
        title="RBI Master Circular",
        url="https://ngodarpan.gov.in/rss/oc/rsrc/RBI_Master_Circular-Chapter-VII.pdf",
        domain="ngodarpan.gov.in",
        snippet="Reporting Requirements to Financial Intelligence Unit",
        retrieved_at=_now(),
    )

    class DummyTavily:
        pass

    status, records, _ = await fetch_darpan_web_records("HELPAGE%INDIA", [fake_pdf_hit], DummyTavily())
    assert status == EvidenceStatus.NOT_FOUND
    assert records[0].evidence_id == "ev_darpan_not_found"


@pytest.mark.asyncio
async def test_discovery_ranks_org_domain_above_unrelated_domain():
    from app.providers.tavily_provider import SearchResultBatch
    from app.services.discovery import DiscoveryService

    claim = parse_upi_uri("upi://pay?pa=vikram@ybl&pn=HelpAge%20India")

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5):
            if "trustee" in query:
                hits = [
                    SearchHit(query=query, title="Random Dir", url="https://to.co.in/helpage", domain="to.co.in", snippet="HelpAge India", retrieved_at=_now()),
                ]
            elif "official website" in query:
                hits = [
                    SearchHit(query=query, title="HelpAge India", url="https://www.helpageindia.org/", domain="helpageindia.org", snippet="Official", retrieved_at=_now()),
                ]
            else:
                hits = []
            return SearchResultBatch(status=EvidenceStatus.OBSERVED if hits else EvidenceStatus.NOT_FOUND, hits=hits)

    res = await DiscoveryService(Settings(tavily_api_key="k"), FakeTavily()).discover(claim)
    assert res.candidate_domains[0] == "helpageindia.org"


@pytest.mark.asyncio
async def test_adverse_search_ignores_substring_fir_in_first():
    from app.collectors.adverse_search import collect_adverse_search
    from app.providers.tavily_provider import SearchResultBatch

    claim = parse_upi_uri("upi://pay?pa=vikram@ybl&pn=HelpAge%20India")

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5):
            return SearchResultBatch(
                status=EvidenceStatus.OBSERVED,
                hits=[
                    SearchHit(
                        query=query,
                        title="HelpAge India",
                        url="https://www.linkedin.com/company/helpage-india",
                        domain="linkedin.com",
                        snippet="HelpAge India is the first registered charity confirmed in 1978.",
                        retrieved_at=_now(),
                    )
                ],
            )

    out = await collect_adverse_search(claim, FakeTavily())
    assert out.records[0].evidence_id == "ev_adverse_clean"


@pytest.mark.asyncio
async def test_discovery_ignores_unrelated_third_party_domains():
    from app.providers.tavily_provider import SearchResultBatch
    from app.services.discovery import DiscoveryService

    claim = parse_upi_uri("upi://pay?pa=localwinter999@ybl&pn=Neighborhood%20Blanket%20Drive")

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5):
            return SearchResultBatch(
                status=EvidenceStatus.OBSERVED,
                hits=[
                    SearchHit(
                        query=query,
                        title="Blanket drive directory",
                        url="https://randomdirectory.example/list",
                        domain="randomdirectory.example",
                        snippet="General winter news article without VPA",
                        retrieved_at=_now(),
                    )
                ],
            )

    res = await DiscoveryService(Settings(tavily_api_key="k"), FakeTavily()).discover(claim)
    assert res.candidate_domains == []


def test_fastapi_endpoints_roundtrip(tmp_path):
    db_file = tmp_path / "test.db"
    from app.api.routes import get_repository
    from app.config.settings import get_settings

    test_settings = Settings(tavily_api_key="", sqlite_db_path=str(db_file))
    test_repo = SqliteInvestigationRepository(str(db_file))

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_repository] = lambda: test_repo

    try:
        client = TestClient(app)
        assert client.get("/health").status_code == 200
        assert client.get("/ready").json()["database_ok"] is True

        resp = client.post(
            "/api/v1/investigations",
            data={"upi_uri": "upi://pay?pa=example@sbi&pn=Test%20Trust"},
        )
        assert resp.status_code == 201
        body = resp.json()
        inv_id = body["investigation_id"]
        assert body["claim"]["pa"] == "example@sbi"
        assert client.get(f"/api/v1/investigations/{inv_id}").status_code == 200
        assert client.get(f"/api/v1/investigations/{inv_id}/graph").status_code == 200
        assert client.get(f"/api/v1/investigations/{inv_id}/evidence").status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_web_crosslink_extract_vpas_ignores_emails_and_includes_give_paths():
    from app.collectors.web_crosslink import BOUNDED_PATHS, _extract_vpas

    for p in ("/give", "/support", "/ways-to-give"):
        assert p in BOUNDED_PATHS

    sample = (
        "Write to contact@aadarana.org or info@mail.aadarana.co.in. "
        "Donate via UPI: 9346005469@icici. Or donations@hopehands!"
    )
    assert _extract_vpas(sample) == ["9346005469@icici", "donations@hopehands"]


@pytest.mark.asyncio
async def test_darpan_adapter_falls_back_to_domain_root_when_pn_has_no_spaces():
    from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records
    from app.providers.tavily_provider import SearchResultBatch

    queries_seen: list[str] = []

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5):
            queries_seen.append(query)
            if '"aadarana"' in query.lower():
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
        "AadaranaHome",
        [],
        FakeTavily(),
        candidate_domains=["www.aadarana.org"],
    )
    assert status == EvidenceStatus.OBSERVED
    assert records[0].metadata["darpan_ids"] == ["AP/2019/0234567"]
    assert any('"aadarana"' in q.lower() for q in queries_seen)
