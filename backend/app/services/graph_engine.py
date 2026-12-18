from datetime import datetime, timezone
import re
import networkx as nx

from app.config.risk_rules import (
    DOMAIN_ESTABLISHED_AGE_DAYS,
    DOMAIN_LOOKALIKE_AGE_DAYS,
    IDENTITY_MODERATE_MATCH_THRESHOLD,
)
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.models.graph import EvidenceGraphPayload, GraphEdge, GraphNode
from app.models.investigation import ParsedUpiClaim
from app.services.discovery import DiscoveryResult
from app.services.identity_matcher import match_names, score_candidate_match


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")[:48] or "unknown"


class GraphBuildOutput:
    def __init__(
        self,
        graph: nx.MultiDiGraph,
        payload: EvidenceGraphPayload,
        context: dict,
    ):
        self.graph = graph
        self.payload = payload
        self.context = context


def build_evidence_graph(
    investigation_id: str,
    claim: ParsedUpiClaim,
    discovery: DiscoveryResult,
    records: list[EvidenceRecord],
) -> GraphBuildOutput:
    """Construct an isolated NetworkX MultiDiGraph with full edge-level provenance."""
    now = datetime.now(timezone.utc)
    g = nx.MultiDiGraph()
    nodes: dict[str, GraphNode] = {}
    edges: list[GraphEdge] = []
    edge_counter = 100

    def add_node(node: GraphNode) -> None:
        if node.node_id not in nodes:
            nodes[node.node_id] = node
            g.add_node(node.node_id, **node.model_dump())

    def add_edge(
        source: str,
        target: str,
        relation: str,
        status: str,
        collector: str,
        source_url: str | None = None,
        excerpt: str | None = None,
        retrieved_at: datetime | None = None,
        match_method: str | None = None,
        confidence: float = 0.0,
        evidence_ids: list[str] | None = None,
    ) -> str:
        nonlocal edge_counter
        edge_counter += 1
        eid = f"e_{edge_counter}"
        edge = GraphEdge(
            edge_id=eid,
            source=source,
            target=target,
            relation=relation,  # type: ignore[arg-type]
            status=status,  # type: ignore[arg-type]
            collector=collector,
            source_url=source_url,
            excerpt=excerpt,
            retrieved_at=retrieved_at or now,
            match_method=match_method,
            confidence=confidence,
            evidence_ids=evidence_ids or [],
        )
        edges.append(edge)
        g.add_edge(source, target, key=eid, **edge.model_dump())
        return eid

    # 1. Seed campaign_claim node with variable optional attributes (not treated as evidence)
    claim_id = f"claim:{investigation_id}"
    claim_attrs = {
        "input_type": claim.input_type,
        "pa": claim.pa,
        "pn_claimed": claim.pn,
        "mc": claim.mc,
        "am": claim.am,
        "tn": claim.tn,
        "supplied_campaign_url": claim.supplied_campaign_url,
        "user_observed_screen_text": claim.user_observed_screen_text,
    }
    add_node(
        GraphNode(
            node_id=claim_id,
            type="campaign_claim",
            label=claim.pn or claim.pa,
            category="claimed",
            attributes={k: v for k, v in claim_attrs.items() if v is not None},
        )
    )

    # 2. Payment handle node
    vpa_id = f"upi:{claim.pa}"
    add_node(
        GraphNode(
            node_id=vpa_id,
            type="payment_handle",
            label=claim.pa,
            category="claimed",
            attributes={"vpa": claim.pa, "merchant_code": claim.mc},
        )
    )
    add_edge(
        claim_id,
        vpa_id,
        relation="REQUESTS_PAYMENT",
        status="observed",
        collector="qr_extractor",
        excerpt=f"QR/URI requests payment to '{claim.pa}' (claimed pn='{claim.pn or 'omitted'}').",
        confidence=1.0,
    )

    # 3. Organisation node
    org_name = claim.pn or f"Unnamed Recipient ({claim.pa})"
    org_id = f"org:{_slug(org_name)}"
    add_node(
        GraphNode(
            node_id=org_id,
            type="organisation",
            label=org_name,
            category="claimed",
            attributes={"claimed_name": claim.pn, "is_named": bool(claim.pn)},
        )
    )
    add_edge(
        claim_id,
        org_id,
        relation="CLAIMS_ORG",
        status="inferred" if not claim.pn else "observed",
        collector="qr_extractor",
        excerpt=f"Claimed payee name in QR 'pn': '{claim.pn}'" if claim.pn else "QR omitted 'pn'.",
        confidence=0.6 if claim.pn else 0.2,
    )

    # Inspect evidence records by collector/signal
    domain_rec = next((r for r in records if r.collector == "domain_intel"), None)
    crosslink_summary = next(
        (r for r in records if r.collector == "web_crosslink" and r.evidence_id in {"ev_crosslink_summary", "ev_crosslink_clean_no_vpa"}),
        None,
    )
    crosslink_unavail = next(
        (r for r in records if r.collector == "web_crosslink" and r.status == EvidenceStatus.UNAVAILABLE),
        None,
    )
    darpan_recs = [r for r in records if r.collector == "ngodarpan_web_adapter"]
    pubreg_recs = [r for r in records if r.collector == "public_reg_extractor" and r.signal_key == "governance"]
    campaign_rec = next((r for r in records if r.signal_key == "campaign_proof"), None)
    adverse_recs = [r for r in records if r.collector == "adverse_search"]
    psp_rec = next((r for r in records if r.collector == "psp_adapter"), None)

    # 4. Registry records & Darpan office bearers
    has_darpan_verified = False
    has_darpan_published_web = False
    has_darpan_self_published = False
    darpan_ids_found: list[str] = []
    people_found: dict[str, str] = {}  # name -> source_url/role

    for rec in darpan_recs:
        if rec.status == EvidenceStatus.OBSERVED:
            d_ids = rec.metadata.get("darpan_ids") or []
            source_type = rec.metadata.get("source_type") or (
                "ngodarpan_gov_in"
                if "ngodarpan.gov.in" in (rec.source_url or "").lower()
                else "published_darpan_id_web"
            )
            source_indep = rec.metadata.get("source_independence") or (
                "independent" if source_type == "ngodarpan_gov_in" else "unknown"
            )

            if source_type == "ngodarpan_gov_in":
                has_darpan_verified = True
                darpan_ids_found.extend(d_ids)
                node_cat = "verified"
                edge_status = "observed"
                reg_label = d_ids[0] if d_ids else "NGO Darpan Listing"
                match_method = "ngodarpan_gov_in"
            elif source_indep == "self_published":
                has_darpan_self_published = True
                node_cat = "warning"
                edge_status = "inferred"
                reg_label = f"{d_ids[0]} (Self-Published)" if d_ids else "Published Darpan ID (Self-Published)"
                match_method = "published_darpan_id_web:self_published"
            else:
                has_darpan_published_web = True
                darpan_ids_found.extend(d_ids)
                node_cat = "warning"
                edge_status = "inferred"
                reg_label = f"{d_ids[0]} (Web-Published)" if d_ids else "Published Darpan ID (Web)"
                match_method = f"published_darpan_id_web:{source_indep}"

            reg_id = f"reg:darpan_{_slug(d_ids[0] if d_ids else 'ngo_darpan_listing')}"
            if reg_id not in nodes:
                add_node(
                    GraphNode(
                        node_id=reg_id,
                        type="registry_record",
                        label=reg_label,
                        category=node_cat,  # type: ignore[arg-type]
                        attributes={"registry": "darpan", **rec.metadata},
                    )
                )
            elif node_cat == "verified":
                nodes[reg_id].category = "verified"
                nodes[reg_id].label = reg_label

            add_edge(
                org_id,
                reg_id,
                relation="REGISTERED_AS",
                status=edge_status,
                collector=rec.collector,
                source_url=rec.source_url,
                excerpt=rec.excerpt,
                retrieved_at=rec.retrieved_at,
                match_method=match_method,
                confidence=rec.confidence,
                evidence_ids=[rec.evidence_id],
            )
            if source_type == "ngodarpan_gov_in" or source_indep != "self_published":
                for person_name in rec.metadata.get("office_bearers") or []:
                    people_found[person_name] = rec.source_url or "ngodarpan.gov.in"
        elif rec.status in {EvidenceStatus.NOT_FOUND, EvidenceStatus.UNAVAILABLE, EvidenceStatus.NOT_APPLICABLE}:
            reg_id = "reg:darpan_check"
            cat = (
                "unavailable"
                if rec.status == EvidenceStatus.UNAVAILABLE
                else ("not_applicable" if rec.status == EvidenceStatus.NOT_APPLICABLE else "missing")
            )
            add_node(
                GraphNode(
                    node_id=reg_id,
                    type="registry_record",
                    label="NGO Darpan (Not Applicable)" if rec.status == EvidenceStatus.NOT_APPLICABLE else "NGO Darpan Check",
                    category=cat,
                    attributes={"status": rec.status.value},
                )
            )
            add_edge(
                org_id,
                reg_id,
                relation="REGISTERED_AS",
                status=rec.status.value,
                collector=rec.collector,
                source_url=rec.source_url,
                excerpt=rec.excerpt,
                retrieved_at=rec.retrieved_at,
                confidence=0.0,
                evidence_ids=[rec.evidence_id],
            )

    # 5. Domain ownership corroboration gate (website CANNOT self-authenticate)
    domain_age_days = domain_rec.metadata.get("domain_age_days") if domain_rec else None
    tls_valid = bool(domain_rec.metadata.get("tls_valid")) if domain_rec else False
    site_darpan_ids = crosslink_summary.metadata.get("darpan_ids", []) if crosslink_summary else []
    darpan_domain_overlap = bool(set(darpan_ids_found) & set(site_darpan_ids))
    is_established_age = domain_age_days is not None and domain_age_days >= DOMAIN_ESTABLISHED_AGE_DAYS
    is_fresh_lookalike = domain_age_days is not None and domain_age_days < DOMAIN_LOOKALIKE_AGE_DAYS
    independent_mentions = len(discovery.all_hits) >= 2 and (domain_age_days is None or domain_age_days >= DOMAIN_LOOKALIKE_AGE_DAYS)
    is_domain_corroborated = bool(
        domain_rec
        and domain_rec.status == EvidenceStatus.OBSERVED
        and not is_fresh_lookalike
        and (darpan_domain_overlap or (is_established_age and tls_valid) or (has_darpan_verified and independent_mentions))
    )

    if domain_rec and domain_rec.metadata.get("domain"):
        host = domain_rec.metadata["domain"]
        dom_id = f"domain:{host}"
        dom_cat = (
            "verified"
            if is_domain_corroborated
            else ("high_risk" if is_fresh_lookalike else ("unavailable" if domain_rec.status == EvidenceStatus.UNAVAILABLE else "warning"))
        )
        add_node(
            GraphNode(
                node_id=dom_id,
                type="domain",
                label=host,
                category=dom_cat,
                attributes={**domain_rec.metadata, "is_corroborated_official": is_domain_corroborated},
            )
        )
        add_edge(
            org_id,
            dom_id,
            relation="HAS_DOMAIN",
            status="observed" if is_domain_corroborated else ("unavailable" if domain_rec.status == EvidenceStatus.UNAVAILABLE else "inferred"),
            collector="domain_intel",
            source_url=domain_rec.source_url,
            excerpt=domain_rec.excerpt,
            retrieved_at=domain_rec.retrieved_at,
            match_method="independent_corroboration" if is_domain_corroborated else "uncorroborated_candidate",
            confidence=0.9 if is_domain_corroborated else 0.35,
            evidence_ids=[domain_rec.evidence_id],
        )

    # 6. Payment consistency edge (org -> payment_handle)
    site_vpas = crosslink_summary.metadata.get("site_vpas", []) if crosslink_summary else []
    vpa_on_site = bool(crosslink_summary and crosslink_summary.metadata.get("vpa_match"))
    vpa_public_urls = campaign_rec.metadata.get("vpa_public_urls", []) if campaign_rec else []

    if crosslink_unavail:
        add_edge(
            org_id,
            vpa_id,
            relation="COLLECTS_VIA",
            status="unavailable",
            collector="web_crosslink",
            source_url=crosslink_unavail.source_url,
            excerpt=crosslink_unavail.excerpt,
            retrieved_at=crosslink_unavail.retrieved_at,
            evidence_ids=[crosslink_unavail.evidence_id],
        )
    elif crosslink_summary:
        if vpa_on_site and is_domain_corroborated:
            add_edge(
                org_id,
                vpa_id,
                relation="COLLECTS_VIA",
                status="observed",
                collector="web_crosslink",
                source_url=crosslink_summary.source_url,
                excerpt=crosslink_summary.excerpt,
                retrieved_at=crosslink_summary.retrieved_at,
                confidence=0.95,
                evidence_ids=[crosslink_summary.evidence_id],
            )
            nodes[vpa_id].category = "verified"
        elif vpa_on_site and not is_domain_corroborated:
            add_edge(
                org_id,
                vpa_id,
                relation="COLLECTS_VIA",
                status="manual_review",
                collector="web_crosslink",
                source_url=crosslink_summary.source_url,
                excerpt=f"VPA appears on site, but domain lacks independent corroboration ({crosslink_summary.excerpt})",
                retrieved_at=crosslink_summary.retrieved_at,
                match_method="uncorroborated_domain_self_assertion",
                confidence=0.3,
                evidence_ids=[crosslink_summary.evidence_id],
            )
            nodes[vpa_id].category = "warning"
        elif site_vpas and not vpa_on_site and is_domain_corroborated:
            add_edge(
                org_id,
                vpa_id,
                relation="COLLECTS_VIA",
                status="contradictory",
                collector="web_crosslink",
                source_url=crosslink_summary.source_url,
                excerpt=f"Corroborated domain lists {site_vpas}, which conflicts with QR VPA '{claim.pa}'.",
                retrieved_at=crosslink_summary.retrieved_at,
                confidence=0.95,
                evidence_ids=[crosslink_summary.evidence_id],
            )
            nodes[vpa_id].category = "high_risk"
        else:
            add_edge(
                org_id,
                vpa_id,
                relation="COLLECTS_VIA",
                status="not_found",
                collector="web_crosslink",
                source_url=crosslink_summary.source_url,
                excerpt=crosslink_summary.excerpt,
                retrieved_at=crosslink_summary.retrieved_at,
                confidence=0.8,
                evidence_ids=[crosslink_summary.evidence_id],
            )
    elif vpa_public_urls:
        add_edge(
            org_id,
            vpa_id,
            relation="COLLECTS_VIA",
            status="inferred",
            collector="public_reg_extractor",
            source_url=vpa_public_urls[0],
            excerpt=f"VPA '{claim.pa}' appears in public search result(s): {', '.join(vpa_public_urls[:2])}.",
            retrieved_at=now,
            confidence=0.65,
            evidence_ids=[campaign_rec.evidence_id] if campaign_rec else [],
        )
        nodes[vpa_id].category = "warning"

    # 7. People & coordinators + Public Identity Matching
    if crosslink_summary:
        for p in crosslink_summary.metadata.get("people") or []:
            people_found.setdefault(p, crosslink_summary.source_url or "")
    if campaign_rec:
        for p in campaign_rec.metadata.get("coordinators") or []:
            people_found.setdefault(p, campaign_rec.source_url or "")

    best_person_sim = 0.0
    best_org_sim = 0.0
    screen_name = claim.user_observed_screen_text

    for person_name, src_url in list(people_found.items())[:6]:
        pid = f"person:{_slug(person_name)}"
        add_node(
            GraphNode(
                node_id=pid,
                type="person",
                label=person_name,
                category="verified" if has_darpan_verified else "claimed",
                attributes={"source_url": src_url},
            )
        )
        add_edge(
            org_id,
            pid,
            relation="COORDINATED_BY",
            status="observed" if has_darpan_verified else "inferred",
            collector="registry_adapter",
            source_url=src_url or None,
            excerpt=f"Public source associates '{person_name}' with '{org_name}'.",
            confidence=0.85 if has_darpan_verified else 0.65,
        )
        if screen_name:
            m = match_names(screen_name, person_name)
            best_person_sim = max(best_person_sim, m.similarity)
            if m.is_moderate_match:
                add_edge(
                    vpa_id,
                    pid,
                    relation="MATCHES_IDENTITY",
                    status="inferred",
                    collector="identity_matcher",
                    excerpt=(
                        f"User-observed screen text '{screen_name}' matches '{person_name}' "
                        f"({round(m.similarity * 100)}% via {m.match_method}); not bank-verified KYC."
                    ),
                    match_method=m.match_method,
                    confidence=m.similarity,
                )

    if screen_name and claim.pn:
        m_org = match_names(screen_name, claim.pn)
        best_org_sim = m_org.similarity
        if m_org.is_moderate_match:
            add_edge(
                vpa_id,
                org_id,
                relation="MATCHES_IDENTITY",
                status="inferred",
                collector="identity_matcher",
                excerpt=(
                    f"User-observed screen text '{screen_name}' matches claimed org '{claim.pn}' "
                    f"({round(m_org.similarity * 100)}% via {m_org.match_method}); not bank-verified KYC."
                ),
                match_method=m_org.match_method,
                confidence=m_org.similarity,
            )

    # Check coherence between QR pn and discovered site/Darpan/domain titles
    public_title_sim = 0.0
    if claim.pn:
        for hit in discovery.all_hits[:10]:
            m_hit = match_names(claim.pn, hit.title)
            public_title_sim = max(public_title_sim, m_hit.similarity)
        if is_domain_corroborated and discovery.candidate_domains:
            dom_root = discovery.candidate_domains[0].split(".", 1)[0]
            public_title_sim = max(public_title_sim, match_names(claim.pn, dom_root).similarity)
        for rec in darpan_recs:
            title = rec.metadata.get("title")
            if title:
                public_title_sim = max(public_title_sim, match_names(claim.pn, title).similarity)

    # Lexical/compound candidate lead from UPI local-part vs claimed org name
    # Strictly 'inferred' candidate lead — NEVER promotes COLLECTS_VIA or lowers risk
    vpa_local = claim.pa.split("@", 1)[0]
    if claim.pn and len(vpa_local) >= 4:
        cand_vpa = score_candidate_match(claim.pn, vpa_local)
        if cand_vpa.similarity >= IDENTITY_MODERATE_MATCH_THRESHOLD:
            add_edge(
                vpa_id,
                org_id,
                relation="MATCHES_IDENTITY",
                status="inferred",
                collector="identity_matcher",
                excerpt=(
                    f"Lexical candidate lead ({cand_vpa.relationship_status}): VPA handle '{vpa_local}' "
                    f"resembles '{claim.pn}' ({round(cand_vpa.similarity * 100)}%, tokens={cand_vpa.possible_tokens}); "
                    "does NOT prove VPA ownership."
                ),
                match_method="+".join(cand_vpa.match_methods),
                confidence=cand_vpa.similarity,
            )

    # 8. PSP Bank-KYC node/edge (unavailable in V1)
    if psp_rec:
        psp_node_id = "person:psp_kyc_unavailable"
        add_node(
            GraphNode(
                node_id=psp_node_id,
                type="person",
                label="Bank KYC Lookup (V1 Unavailable)",
                category="unavailable",
                attributes={"vpa": claim.pa},
            )
        )
        add_edge(
            vpa_id,
            psp_node_id,
            relation="PAYS_TO",
            status=psp_rec.status.value,
            collector="psp_adapter",
            excerpt=psp_rec.excerpt,
            retrieved_at=psp_rec.retrieved_at,
            evidence_ids=[psp_rec.evidence_id],
        )

    # 9. Adverse event nodes
    credible_adverse = False
    unverified_adverse = False
    for idx, rec in enumerate(adverse_recs):
        if rec.evidence_id == "ev_adverse_clean" or rec.status == EvidenceStatus.UNAVAILABLE:
            continue
        is_cred = bool(rec.metadata.get("is_credible_source"))
        if is_cred:
            credible_adverse = True
        else:
            unverified_adverse = True
        adv_id = f"adv:{idx}"
        add_node(
            GraphNode(
                node_id=adv_id,
                type="adverse_event",
                label=rec.metadata.get("title") or "Adverse Mention",
                category="high_risk" if is_cred else "warning",
                attributes=rec.metadata,
            )
        )
        add_edge(
            org_id,
            adv_id,
            relation="FLAGGED_IN",
            status="observed" if is_cred else "manual_review",
            collector="adverse_search",
            source_url=rec.source_url,
            excerpt=rec.excerpt,
            retrieved_at=rec.retrieved_at,
            confidence=rec.confidence,
            evidence_ids=[rec.evidence_id],
        )

    if has_darpan_verified and is_domain_corroborated and vpa_on_site and not credible_adverse:
        nodes[org_id].category = "verified"
    elif credible_adverse or (site_vpas and not vpa_on_site and is_domain_corroborated):
        nodes[org_id].category = "high_risk"

    context = {
        "has_darpan_verified": has_darpan_verified,
        "has_darpan_published_web": has_darpan_published_web,
        "has_darpan_self_published": has_darpan_self_published,
        "has_tax_mentions": bool(
            (crosslink_summary and crosslink_summary.metadata.get("tax_mentions"))
            or any(r.metadata.get("tax_mentions") for r in pubreg_recs)
        ),
        "is_domain_corroborated": is_domain_corroborated,
        "domain_age_days": domain_age_days,
        "tls_valid": tls_valid,
        "vpa_on_site": vpa_on_site,
        "site_vpas": site_vpas,
        "vpa_public_urls": vpa_public_urls,
        "people_count": len(people_found),
        "best_person_sim": best_person_sim,
        "best_org_sim": best_org_sim,
        "public_title_sim": public_title_sim,
        "credible_adverse": credible_adverse,
        "unverified_adverse": unverified_adverse,
        "discovery_status": discovery.status,
        "has_multi_year_history": bool(campaign_rec and campaign_rec.metadata.get("has_multi_year_history")),
        "hit_count": campaign_rec.metadata.get("hit_count", 0) if campaign_rec else 0,
        "independent_domain_count": campaign_rec.metadata.get("independent_domain_count", 1) if campaign_rec else 0,
    }
    return GraphBuildOutput(
        graph=g,
        payload=EvidenceGraphPayload(nodes=list(nodes.values()), edges=edges),
        context=context,
    )
