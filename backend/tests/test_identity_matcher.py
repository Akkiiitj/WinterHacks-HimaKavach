from datetime import datetime, timezone
import pytest

from app.collectors.adverse_search import collect_adverse_search
from app.collectors.registries.ngodarpan_web_adapter import fetch_darpan_web_records
from app.config.settings import Settings
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.providers.tavily_provider import SearchHit, SearchResultBatch
from app.services.discovery import DiscoveryResult, DiscoveryService
from app.services.graph_engine import build_evidence_graph
from app.services.identity_matcher import (
    match_names,
    normalize_text_with_trace,
    promote_candidate_relationship,
    rank_entity_candidates,
    score_candidate_match,
    segment_compound_word,
)
from app.services.qr_extractor import parse_upi_uri
from app.services.risk_engine import evaluate_risk


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_1_exact_organisation_match():
    c = score_candidate_match("Aaradana Foundation", "Aaradana")
    assert c.similarity == 1.0
    assert "exact_normalised" in c.match_methods
    assert c.relationship_status == "candidate"


def test_2_organisation_embedded_in_longer_sentence():
    c = score_candidate_match("Aaradana", "Support Aaradana winter relief campaign")
    assert c.similarity >= 0.85
    assert c.relationship_status == "candidate"


def test_3_concatenated_org_and_payment_suffix():
    c = score_candidate_match("Aaradana Foundation", "AARDANAPAYMENT")
    assert "payment" in c.possible_tokens
    assert c.similarity >= 0.80
    assert "compound_word_analysis" in c.match_methods
    assert c.relationship_status == "candidate"


def test_4_concatenated_org_and_donation_or_support_affixes():
    for text in ("AARADANADONATION", "SUPPORTAARADANA", "AARADANFOUNDATION"):
        c = score_candidate_match("Aaradana", text)
        assert c.similarity >= 0.78, f"Failed on {text}: {c}"
        assert "compound_word_analysis" in c.match_methods


def test_5_missing_spaces_and_punctuation():
    segs = segment_compound_word("AADARANATHEHOMEFORORPHANEDNEEDYST", extra_vocab=["aadarana"])
    assert "aadarana" in segs
    m = match_names("AADARANATHEHOMEFORORPHANEDNEEDYST", "Aadarana Home")
    assert m.is_strong_match
    m_punct = match_names("Help-Age.India", "HelpAge India")
    assert m_punct.is_strong_match


def test_6_minor_spelling_variations():
    c = score_candidate_match("Aaradana", "Aardana")
    assert c.similarity >= 0.80
    assert "character_similarity" in c.match_methods


def test_7_initials_and_abbreviations():
    c = score_candidate_match("Suresh Kumar Iyer", "S K IYER")
    assert c.similarity >= 0.82
    assert "initial_expansion+surname_match" in c.match_methods
    assert c.relationship_status == "candidate"


def test_8_unicode_normalisation_preserves_original_and_trace():
    res = normalize_text_with_trace("Āａｒａｄａｎａ Foundation!")
    assert res.original_text == "Āａｒａｄａｎａ Foundation!"
    assert res.normalised_text == "aaradana"
    assert "unicode_nfkc" in res.transformations
    assert "diacritic_fold" in res.transformations


def test_9_multiple_possible_organisation_candidates_ranking():
    ranked = rank_entity_candidates(
        ["Goonj Relief", "Aaradana Foundation", "HelpAge India"],
        "Donate to AARDANAPAYMENT Foundation",
    )
    assert ranked
    assert ranked[0].candidate_entity == "Aaradana Foundation"


def test_10_very_short_names_do_not_false_positive():
    assert score_candidate_match("Aid", "Paid").similarity < 0.65
    assert score_candidate_match("Om", "Home").similarity < 0.65


def test_11_common_words_resembling_org_names_do_not_false_positive():
    assert score_candidate_match("Seva", "Several").similarity < 0.65
    assert score_candidate_match("Hope", "Hopefully").similarity < 0.65
    assert score_candidate_match("Hope Foundation", "Care Foundation").similarity < 0.65


def test_12_ambiguous_matches_flagged_for_manual_review():
    ranked = rank_entity_candidates(
        ["Aaradana Foundation", "Aradana Foundation"],
        "AARADANADONATION",
    )
    assert len(ranked) >= 2
    assert ranked[0].relationship_status == "ambiguous_manual_review"
    assert ranked[1].relationship_status == "ambiguous_manual_review"


def test_13_no_independent_evidence_never_confirms_or_lowers_risk():
    cand = score_candidate_match("Aaradana Foundation", "aardanapayment")
    not_promoted = promote_candidate_relationship(cand, independent_evidence_ids=[], is_corroborated=False)
    assert not_promoted.relationship_status == "candidate"

    # Graph + Risk integration: lexical VPA match alone must NOT mark COLLECTS_VIA observed
    claim = parse_upi_uri("upi://pay?pa=aardanapayment@okaxis&pn=Aaradana%20Foundation")
    discovery = DiscoveryResult(status=EvidenceStatus.NOT_FOUND, retrieved_at=_now())
    records = [
        EvidenceRecord(evidence_id="ev_domain_missing", collector="domain_intel", signal_key="web_domain", status=EvidenceStatus.MISSING, excerpt="No website", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_darpan_not_found", collector="ngodarpan_web_adapter", signal_key="governance", status=EvidenceStatus.NOT_FOUND, excerpt="None", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_campaign_not_found", collector="discovery", signal_key="campaign_proof", status=EvidenceStatus.NOT_FOUND, excerpt="None", retrieved_at=_now()),
        EvidenceRecord(evidence_id="ev_adverse_clean", collector="adverse_search", signal_key="adverse_media", status=EvidenceStatus.OBSERVED, excerpt="Clean", retrieved_at=_now(), metadata={"is_clean": True}),
    ]
    g = build_evidence_graph("inv_lex", claim, discovery, records)
    risk = evaluate_risk(claim, records, g.context)

    assert not any(e.relation == "COLLECTS_VIA" and e.status == "observed" for e in g.payload.edges)
    assert any(e.relation == "MATCHES_IDENTITY" and e.status == "inferred" for e in g.payload.edges)
    assert risk.risk_band == "insufficient_evidence"


def test_14_independently_corroborated_evidence_promotes_relationship():
    cand = score_candidate_match("Aaradana Foundation", "AARDANAPAYMENT", evidence_ids=["ev_site_1"])
    promoted = promote_candidate_relationship(
        cand,
        independent_evidence_ids=["ev_darpan_0", "ev_domain_intel"],
        is_corroborated=True,
    )
    assert promoted.relationship_status == "confirmed"
    assert "ev_darpan_0" in promoted.evidence_ids


@pytest.mark.asyncio
async def test_integration_single_token_and_concatenated_across_collectors():
    # 1. Discovery matches concatenated VPA/pn to aadarana.org
    claim = parse_upi_uri("upi://pay?pa=aardanapayment@okaxis&pn=AARDANAPAYMENT")

    class FakeTavily:
        async def search(self, query: str, max_results: int = 5):
            if "ngodarpan.gov.in" in query:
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
            if "fraud" in query:
                return SearchResultBatch(
                    status=EvidenceStatus.OBSERVED,
                    hits=[
                        SearchHit(
                            query=query,
                            title="Aaradana charity scam complaint",
                            url="https://news.example/report",
                            domain="news.example",
                            snippet="Complaint filed regarding AARDANAPAYMENT",
                            retrieved_at=_now(),
                        )
                    ],
                )
            return SearchResultBatch(
                status=EvidenceStatus.OBSERVED,
                hits=[
                    SearchHit(
                        query=query,
                        title="Aadarana Official Site",
                        url="https://aadarana.org/",
                        domain="aadarana.org",
                        snippet="Official page",
                        retrieved_at=_now(),
                    )
                ],
            )

    tavily = FakeTavily()
    disc = await DiscoveryService(Settings(tavily_api_key="k"), tavily).discover(claim)
    assert "aadarana.org" in disc.candidate_domains

    darpan_status, darpan_recs, _ = await fetch_darpan_web_records("AARDANAPAYMENT", [], tavily)
    assert darpan_status == EvidenceStatus.OBSERVED
    assert darpan_recs[0].metadata["darpan_ids"] == ["AP/2019/0234567"]

    adv_out = await collect_adverse_search(claim, tavily)
    assert adv_out.records[0].evidence_id != "ev_adverse_clean"


def test_long_bank_truncated_concatenated_pn_segments_without_extra_vocab():
    segs = segment_compound_word("AADARANATHEHOMEFORORPHANEDNEEDYST")
    assert segs == ["aadarana", "the", "home", "for", "orphaned", "needy", "st"]
    assert segment_compound_word("hopefully") == ["hopefully"]
