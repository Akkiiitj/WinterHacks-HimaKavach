from datetime import datetime, timezone
import json
import logging
import uuid

from app.collectors.psp_adapter import PspAdapter
from app.config.risk_rules import RISK_RULES_VERSION
from app.config.settings import Settings
from app.models.investigation import InvestigationReport, ParsedUpiClaim
from app.providers.bedrock_claude_provider import BedrockClaudeProvider
from app.providers.tavily_provider import TavilyProvider
from app.repositories.base import InvestigationRepository
from app.services.cache_manager import CacheManager
from app.services.collector_runner import run_all_collectors
from app.services.discovery import DiscoveryService
from app.services.explanation_service import generate_validated_explanation
from app.services.fundraiser_classifier import classify_fundraiser
from app.services.graph_engine import build_evidence_graph
from app.services.qr_extractor import decode_qr_bytes, parse_upi_uri
from app.services.risk_engine import evaluate_risk

logger = logging.getLogger("winterguard.investigation")


async def run_investigation(
    *,
    settings: Settings,
    repository: InvestigationRepository,
    qr_image_bytes: bytes | None = None,
    upi_uri: str | None = None,
    campaign_url: str | None = None,
    user_observed_screen_text: str | None = None,
    tavily_provider: TavilyProvider | None = None,
    bedrock_provider: BedrockClaudeProvider | None = None,
    psp_adapter: PspAdapter | None = None,
) -> InvestigationReport:
    """Execute the full deterministic 6-stage verification pipeline and persist the report."""
    now = datetime.now(timezone.utc)
    inv_id = f"inv_{uuid.uuid4().hex[:12]}"

    # Stage 1: QR Decode & Deterministic Claim Parsing
    if qr_image_bytes is not None:
        raw_uri = decode_qr_bytes(qr_image_bytes, settings)
        claim: ParsedUpiClaim = parse_upi_uri(
            raw_uri,
            input_type="qr_image",
            supplied_campaign_url=campaign_url,
            user_observed_screen_text=user_observed_screen_text,
        )
    elif upi_uri and upi_uri.strip():
        claim = parse_upi_uri(
            upi_uri,
            input_type="upi_uri",
            supplied_campaign_url=campaign_url,
            user_observed_screen_text=user_observed_screen_text,
        )
    else:
        raise ValueError("Provide either a QR image file or a upi:// payment URI.")

    tavily = tavily_provider or TavilyProvider(settings)
    bedrock = bedrock_provider or BedrockClaudeProvider(settings)
    psp = psp_adapter or PspAdapter()
    cache = CacheManager(settings)

    # Stage 2: Web Discovery (Tavily only + 1h cache)
    discovery = await DiscoveryService(
        settings=settings, tavily=tavily, bedrock=bedrock, cache=cache
    ).discover(claim)

    # Classify fundraiser structure before selecting applicable collectors
    classification = classify_fundraiser(claim=claim, discovery_hits=discovery.all_hits)

    # Stage 3: Bounded Concurrent Collectors (max 5 via Semaphore, Darpan in parallel)
    outcomes, records = await run_all_collectors(
        claim=claim,
        discovery=discovery,
        settings=settings,
        tavily=tavily,
        psp_adapter=psp,
        classification=classification,
        cache=cache,
    )

    # Stage 4: Identity Resolution & Provenance Graph
    graph_out = build_evidence_graph(
        investigation_id=inv_id,
        claim=claim,
        discovery=discovery,
        records=records,
    )

    # Stage 5: Deterministic Risk & Applicable-Weight Coverage Engine
    risk = evaluate_risk(
        claim=claim,
        records=records,
        ctx=graph_out.context,
        classification=classification,
    )

    # Stage 6: Validated Grounded Explanation & Persistence
    explanation = generate_validated_explanation(
        bedrock=bedrock,
        claim=claim,
        outcomes=outcomes,
        records=records,
        graph=graph_out.payload,
        risk=risk,
    )

    report = InvestigationReport(
        investigation_id=inv_id,
        created_at=now,
        updated_at=datetime.now(timezone.utc),
        schema_version=settings.schema_version,
        rules_version=RISK_RULES_VERSION,
        claim=claim,
        fundraiser_classification=classification,
        collector_outcomes=outcomes,
        evidence_records=records,
        graph=graph_out.payload,
        risk=risk,
        explanation=explanation,
        metadata={
            "discovery_status": discovery.status.value,
            "fundraiser_type": classification.fundraiser_type,
            "queries_executed": discovery.queries_executed,
            "candidate_domains": discovery.candidate_domains,
            "social_urls": discovery.social_urls,
        },
    )

    repository.save(report)

    logger.info(
        json.dumps(
            {
                "event": "investigation_completed",
                "investigation_id": inv_id,
                "risk_band": risk.risk_band,
                "coverage_band": risk.coverage_band,
                "coverage_score": risk.coverage_score,
                "collector_latencies_ms": {o.collector: o.duration_ms for o in outcomes},
                "collector_statuses": {o.collector: o.status.value for o in outcomes},
                "explanation_mode": explanation.mode,
            }
        )
    )
    return report
