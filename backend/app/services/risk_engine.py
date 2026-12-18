from app.config.risk_rules import (
    COVERAGE_HIGH_LOWER,
    COVERAGE_INSUFFICIENT_UPPER,
    DOMAIN_ESTABLISHED_AGE_DAYS,
    DOMAIN_FRESH_AGE_DAYS,
    DOMAIN_LOOKALIKE_AGE_DAYS,
    IDENTITY_HIGH_MATCH_THRESHOLD,
    RISK_HIGH_LOWER,
    RISK_LOW_UPPER,
    RISK_RULES_VERSION,
    SIGNAL_WEIGHTS,
)
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.models.investigation import (
    CoverageBand,
    FundraiserClassification,
    ParsedUpiClaim,
    RiskAssessment,
    RiskBand,
    SignalAssessment,
)

PERSONAL_PSP_HANDLES = {
    "ybl",
    "okicici",
    "oksbi",
    "okhdfcbank",
    "okaxis",
    "paytm",
    "ibl",
    "axl",
    "apl",
    "upi",
    "fbl",
    "barodampay",
}


def _is_personal_style_vpa(vpa: str, mc: str | None) -> bool:
    if mc and mc != "0000":
        return False
    handle = vpa.split("@", 1)[-1].lower()
    return handle in PERSONAL_PSP_HANDLES


def _eids_for(records: list[EvidenceRecord], signal_key: str) -> list[str]:
    return [r.evidence_id for r in records if r.signal_key == signal_key]


def evaluate_risk(
    claim: ParsedUpiClaim,
    records: list[EvidenceRecord],
    ctx: dict,
    classification: FundraiserClassification | None = None,
) -> RiskAssessment:
    """Compute deterministic Risk (R), Coverage (Cov), and hard-rule overrides."""
    signals: list[SignalAssessment] = []
    manual_review_required = False
    is_informal_non_ngo = bool(
        classification is not None
        and classification.fundraiser_type in {"informal_community_group", "individual_fundraiser", "event_based_fundraiser"}
        and not classification.claims_formal_registration
    )

    # 1. Public Entity Linkage (0.15) — active in V1
    pub_eids = _eids_for(records, "public_entity_linkage")
    if ctx["discovery_status"] == EvidenceStatus.UNAVAILABLE and not claim.user_observed_screen_text and not ctx["people_count"]:
        signals.append(
            SignalAssessment(
                signal_key="public_entity_linkage",
                label="Public Entity Linkage",
                weight=SIGNAL_WEIGHTS["public_entity_linkage"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Public search unavailable and no public entity links could be compared.",
                evidence_ids=pub_eids,
            )
        )
    else:
        if claim.user_observed_screen_text:
            best_sim = max(ctx["best_org_sim"], ctx["best_person_sim"])
            if ctx["best_org_sim"] >= IDENTITY_HIGH_MATCH_THRESHOLD:
                s_pub, st_pub = 0.15, EvidenceStatus.OBSERVED
                reason = "User-observed screen text strongly matches claimed organisation name (still not bank KYC)."
            elif ctx["best_person_sim"] >= IDENTITY_HIGH_MATCH_THRESHOLD:
                s_pub, st_pub = 0.35, EvidenceStatus.MANUAL_REVIEW
                manual_review_required = True
                reason = "User-observed screen text matches a publicly listed coordinator/trustee (delegated/manual review)."
            else:
                s_pub, st_pub = round(max(0.55, 1.0 - best_sim), 4), EvidenceStatus.MANUAL_REVIEW
                manual_review_required = True
                reason = "User-observed screen text does not clearly match claimed org or listed coordinators."
        elif ctx["public_title_sim"] >= IDENTITY_HIGH_MATCH_THRESHOLD or (ctx["has_darpan_verified"] and ctx["people_count"] > 0):
            s_pub, st_pub = 0.15, EvidenceStatus.OBSERVED
            reason = "Claimed organisation name aligns consistently with independent public search/Darpan listings."
        elif ctx["hit_count"] > 0:
            s_pub, st_pub = 0.45, EvidenceStatus.OBSERVED
            reason = "Partial public name alignment found across web discovery results."
        else:
            s_pub, st_pub = None, EvidenceStatus.MISSING
            reason = "No independent public entity records found to compare against claimed name."

        signals.append(
            SignalAssessment(
                signal_key="public_entity_linkage",
                label="Public Entity Linkage",
                weight=SIGNAL_WEIGHTS["public_entity_linkage"],
                status=st_pub,
                risk_score=s_pub,
                counts_toward_coverage=st_pub in {EvidenceStatus.OBSERVED, EvidenceStatus.MANUAL_REVIEW},
                included_in_risk_denominator=s_pub is not None,
                reason=reason,
                evidence_ids=pub_eids,
            )
        )

    # 2. PSP Bank-KYC Match (0.10) — unavailable in V1 without authorised PSP API
    psp_rec = next((r for r in records if r.collector == "psp_adapter"), None)
    signals.append(
        SignalAssessment(
            signal_key="psp_bank_kyc",
            label="PSP Bank-KYC Match",
            weight=SIGNAL_WEIGHTS["psp_bank_kyc"],
            status=EvidenceStatus.UNAVAILABLE,
            reason=psp_rec.excerpt if psp_rec and psp_rec.excerpt else "No authorised PSP integration in V1.",
            evidence_ids=_eids_for(records, "psp_bank_kyc"),
        )
    )

    # 3. Governance (0.20)
    gov_eids = _eids_for(records, "governance")
    darpan_unavail = any(
        r.collector == "ngodarpan_web_adapter" and r.status == EvidenceStatus.UNAVAILABLE for r in records
    )
    darpan_not_app = any(
        r.collector == "ngodarpan_web_adapter" and r.status == EvidenceStatus.NOT_APPLICABLE for r in records
    )
    if ctx["has_darpan_verified"] and ctx["has_tax_mentions"]:
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.0,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Public NGO Darpan listing and 12A/80G tax references observed.",
                evidence_ids=gov_eids,
            )
        )
    elif ctx["has_darpan_verified"]:
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.15,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Public NGO Darpan listing observed; 12A/80G status not separately confirmed.",
                evidence_ids=gov_eids,
            )
        )
    elif ctx.get("has_darpan_published_web"):
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.20 if ctx["has_tax_mentions"] else 0.30,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Published NGO Darpan ID found in third-party web records — not live portal verified.",
                evidence_ids=gov_eids,
            )
        )
    elif ctx["people_count"] > 0 and ctx["has_multi_year_history"]:
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.45,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="No Darpan listing found, but verifiable coordinator + multi-year grassroots history observed.",
                evidence_ids=gov_eids,
            )
        )
    elif ctx.get("has_darpan_self_published"):
        manual_review_required = True
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.MANUAL_REVIEW,
                risk_score=0.55,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Self-published Darpan ID found on website only — not live portal verified or independently corroborated.",
                evidence_ids=gov_eids,
            )
        )
    elif is_informal_non_ngo or darpan_not_app:
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.NOT_APPLICABLE,
                reason="NGO registration check is not applicable for informal/individual fundraiser without formal NGO claims.",
                evidence_ids=gov_eids,
            )
        )
    elif darpan_unavail:
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Darpan public search was unavailable.",
                evidence_ids=gov_eids,
            )
        )
    else:
        # Missing Darpan on an unindexed/grassroots campaign is NOT proof of fraud
        signals.append(
            SignalAssessment(
                signal_key="governance",
                label="Governance & Registry",
                weight=SIGNAL_WEIGHTS["governance"],
                status=EvidenceStatus.MISSING,
                reason="No NGO Darpan listing or multi-year governance history found (not treated as fraud).",
                evidence_ids=gov_eids,
            )
        )

    # 4. Payment Consistency (0.20)
    pay_eids = _eids_for(records, "payment_consistency")
    crosslink_out = [r for r in records if r.collector == "web_crosslink"]
    if any(r.status == EvidenceStatus.UNAVAILABLE for r in crosslink_out) and not ctx["vpa_public_urls"]:
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Candidate website could not be inspected (blocked or unreachable).",
                evidence_ids=pay_eids,
            )
        )
    elif ctx["is_domain_corroborated"] and ctx["vpa_on_site"]:
        personal_vpa = _is_personal_style_vpa(claim.pa, claim.mc)
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.30 if personal_vpa else 0.0,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason=(
                    "QR VPA matches corroborated official site (personal-handle style VPA)."
                    if personal_vpa
                    else "QR VPA directly matches corroborated official website."
                ),
                evidence_ids=pay_eids,
            )
        )
    elif ctx["is_domain_corroborated"] and ctx["site_vpas"] and not ctx["vpa_on_site"]:
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.CONTRADICTORY,
                risk_score=1.0,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason=f"Corroborated domain lists {ctx['site_vpas']}, contradicting QR VPA '{claim.pa}'.",
                evidence_ids=pay_eids,
            )
        )
    elif ctx["vpa_on_site"] and not ctx["is_domain_corroborated"]:
        manual_review_required = True
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.MANUAL_REVIEW,
                risk_score=0.70,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="QR VPA appears on website, but website lacks independent corroboration (cannot self-verify).",
                evidence_ids=pay_eids,
            )
        )
    elif any(r.status == EvidenceStatus.NOT_FOUND for r in crosslink_out):
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.NOT_FOUND,
                risk_score=0.65,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Website inspected cleanly, but no UPI VPA was published on scanned pages.",
                evidence_ids=pay_eids,
            )
        )
    elif ctx["vpa_public_urls"]:
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.35,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="No official website, but QR VPA appears in public campaign/receipt mentions.",
                evidence_ids=pay_eids,
            )
        )
    else:
        signals.append(
            SignalAssessment(
                signal_key="payment_consistency",
                label="Payment Consistency",
                weight=SIGNAL_WEIGHTS["payment_consistency"],
                status=EvidenceStatus.MISSING,
                reason="No website or public VPA listing available to cross-check payment consistency.",
                evidence_ids=pay_eids,
            )
        )

    # 5. Web & Domain (0.15)
    dom_eids = _eids_for(records, "web_domain")
    dom_rec = next((r for r in records if r.collector == "domain_intel"), None)
    if not dom_rec or dom_rec.status == EvidenceStatus.MISSING:
        if is_informal_non_ngo:
            signals.append(
                SignalAssessment(
                    signal_key="web_domain",
                    label="Web & Domain",
                    weight=SIGNAL_WEIGHTS["web_domain"],
                    status=EvidenceStatus.NOT_APPLICABLE,
                    reason="Optional website absent for informal/individual fundraiser (excluded from coverage denominator).",
                    evidence_ids=dom_eids,
                )
            )
        else:
            signals.append(
                SignalAssessment(
                    signal_key="web_domain",
                    label="Web & Domain",
                    weight=SIGNAL_WEIGHTS["web_domain"],
                    status=EvidenceStatus.MISSING,
                    reason="Organisation has no website; domain checks skipped without risk penalty.",
                    evidence_ids=dom_eids,
                )
            )
    elif dom_rec.status == EvidenceStatus.UNAVAILABLE:
        signals.append(
            SignalAssessment(
                signal_key="web_domain",
                label="Web & Domain",
                weight=SIGNAL_WEIGHTS["web_domain"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Domain WHOIS and TLS telemetry were unavailable.",
                evidence_ids=dom_eids,
            )
        )
    else:
        age = ctx["domain_age_days"]
        tls_ok = ctx["tls_valid"]
        if age is not None and age < DOMAIN_FRESH_AGE_DAYS:
            s_dom, msg = 0.95, f"Domain is freshly registered ({age} days old)."
        elif age is not None and age < DOMAIN_LOOKALIKE_AGE_DAYS:
            s_dom, msg = 0.70, f"Domain is relatively recent ({age} days old)."
        elif age is not None and age < DOMAIN_ESTABLISHED_AGE_DAYS:
            s_dom, msg = 0.40, f"Domain age is {age} days (moderate history)."
        elif age is not None and tls_ok:
            s_dom, msg = 0.10, f"Domain is established ({age} days old) with valid TLS."
        elif age is not None:
            s_dom, msg = 0.35, f"Domain age is {age} days, but TLS validation failed."
        else:
            s_dom, msg = (0.35 if tls_ok else 0.60), "WHOIS age redacted/unavailable; scored on TLS reachability."

        signals.append(
            SignalAssessment(
                signal_key="web_domain",
                label="Web & Domain",
                weight=SIGNAL_WEIGHTS["web_domain"],
                status=EvidenceStatus.OBSERVED,
                risk_score=s_dom,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason=msg,
                evidence_ids=dom_eids,
            )
        )

    # 6. Campaign Proof (0.10)
    camp_eids = _eids_for(records, "campaign_proof")
    if ctx["discovery_status"] == EvidenceStatus.UNAVAILABLE:
        signals.append(
            SignalAssessment(
                signal_key="campaign_proof",
                label="Campaign Proof",
                weight=SIGNAL_WEIGHTS["campaign_proof"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Web discovery was unavailable; campaign history could not be assessed.",
                evidence_ids=camp_eids,
            )
        )
    elif ctx["has_multi_year_history"] and ctx["hit_count"] >= 2 and ctx.get("independent_domain_count", 1) >= 1:
        signals.append(
            SignalAssessment(
                signal_key="campaign_proof",
                label="Campaign Proof",
                weight=SIGNAL_WEIGHTS["campaign_proof"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.15,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Multi-year public activity and independent campaign references observed.",
                evidence_ids=camp_eids,
            )
        )
    elif ctx["hit_count"] >= 1:
        signals.append(
            SignalAssessment(
                signal_key="campaign_proof",
                label="Campaign Proof",
                weight=SIGNAL_WEIGHTS["campaign_proof"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.45,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Self-published or limited online mentions found without independent multi-year corroboration.",
                evidence_ids=camp_eids,
            )
        )
    else:
        signals.append(
            SignalAssessment(
                signal_key="campaign_proof",
                label="Campaign Proof",
                weight=SIGNAL_WEIGHTS["campaign_proof"],
                status=EvidenceStatus.NOT_FOUND,
                risk_score=0.75,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Web discovery ran cleanly and found zero public campaign history.",
                evidence_ids=camp_eids,
            )
        )

    # 7. Adverse Media (0.10)
    adv_eids = _eids_for(records, "adverse_media")
    adv_unavail = any(r.collector == "adverse_search" and r.status == EvidenceStatus.UNAVAILABLE for r in records)
    if adv_unavail:
        signals.append(
            SignalAssessment(
                signal_key="adverse_media",
                label="Adverse Media",
                weight=SIGNAL_WEIGHTS["adverse_media"],
                status=EvidenceStatus.UNAVAILABLE,
                reason="Adverse media search unavailable.",
                evidence_ids=adv_eids,
            )
        )
    elif ctx["credible_adverse"]:
        signals.append(
            SignalAssessment(
                signal_key="adverse_media",
                label="Adverse Media",
                weight=SIGNAL_WEIGHTS["adverse_media"],
                status=EvidenceStatus.OBSERVED,
                risk_score=1.0,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Credible news/official adverse report matching subject found.",
                evidence_ids=adv_eids,
            )
        )
    elif ctx["unverified_adverse"]:
        manual_review_required = True
        signals.append(
            SignalAssessment(
                signal_key="adverse_media",
                label="Adverse Media",
                weight=SIGNAL_WEIGHTS["adverse_media"],
                status=EvidenceStatus.MANUAL_REVIEW,
                risk_score=0.50,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Unverified online complaint/dispute found; flagged for manual review (not confirmed fact).",
                evidence_ids=adv_eids,
            )
        )
    else:
        signals.append(
            SignalAssessment(
                signal_key="adverse_media",
                label="Adverse Media",
                weight=SIGNAL_WEIGHTS["adverse_media"],
                status=EvidenceStatus.OBSERVED,
                risk_score=0.0,
                counts_toward_coverage=True,
                included_in_risk_denominator=True,
                reason="Adverse media search completed with zero matching fraud/notice reports.",
                evidence_ids=adv_eids,
            )
        )

    # Aggregate Coverage (excluding not_applicable checks from denominator) & Weighted Risk
    applicable_weight = sum(s.weight for s in signals if s.status != EvidenceStatus.NOT_APPLICABLE)
    assessed_weight = sum(s.weight for s in signals if s.counts_toward_coverage)
    cov = round(assessed_weight / applicable_weight, 4) if applicable_weight > 0 else 0.0
    denom = sum(s.weight for s in signals if s.included_in_risk_denominator and s.risk_score is not None)
    risk_score = (
        round(
            sum(s.weight * s.risk_score for s in signals if s.included_in_risk_denominator and s.risk_score is not None)
            / denom,
            4,
        )
        if denom > 0
        else None
    )

    if cov < COVERAGE_INSUFFICIENT_UPPER:
        coverage_band: CoverageBand = "insufficient_evidence"
    elif cov < COVERAGE_HIGH_LOWER:
        coverage_band = "moderate_coverage"
    else:
        coverage_band = "high_coverage"

    # Hard Rules & Gates
    hard_rule: str | None = None
    if ctx["is_domain_corroborated"] and ctx["site_vpas"] and not ctx["vpa_on_site"]:
        hard_rule = "HR-1_VERIFIED_DOMAIN_VPA_CONTRADICTION"
        risk_band: RiskBand = "high_risk"
    elif coverage_band == "insufficient_evidence":
        hard_rule = "HR-2_INSUFFICIENT_EVIDENCE_GATE"
        risk_band = "insufficient_evidence"
    elif risk_score is None:
        risk_band = "insufficient_evidence"
    elif risk_score >= RISK_HIGH_LOWER:
        risk_band = "high_risk"
    elif risk_score >= RISK_LOW_UPPER or manual_review_required:
        risk_band = "caution"
    else:
        risk_band = "lower_observed_risk"

    # Unlinked personal VPA caution guard (never automatic fraud)
    if (
        risk_band == "lower_observed_risk"
        and _is_personal_style_vpa(claim.pa, claim.mc)
        and not ctx["vpa_on_site"]
    ):
        hard_rule = hard_rule or "HR-3_UNLINKED_PERSONAL_VPA_CAUTION"
        manual_review_required = True
        risk_band = "caution"

    return RiskAssessment(
        risk_score=risk_score,
        risk_band=risk_band,
        coverage_score=cov,
        coverage_band=coverage_band,
        hard_rule_triggered=hard_rule,
        manual_review_required=manual_review_required,
        signals=signals,
        rules_version=RISK_RULES_VERSION,
    )
