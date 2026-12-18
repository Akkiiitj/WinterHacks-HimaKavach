import asyncio
from datetime import datetime, timezone
import re
from urllib.parse import urlparse
from pydantic import BaseModel, Field

from app.config.risk_rules import (
    AGGREGATOR_AND_SOCIAL_HOSTS,
    GENERIC_NON_DISTINCTIVE_WORDS,
    IDENTITY_HIGH_MATCH_THRESHOLD,
)
from app.config.settings import Settings
from app.models.evidence import EvidenceStatus
from app.models.investigation import ParsedUpiClaim
from app.providers.bedrock_claude_provider import BedrockClaudeProvider
from app.providers.tavily_provider import SearchHit, TavilyProvider
from app.services.cache_manager import CacheManager
from app.services.identity_matcher import (
    normalize_text_with_trace,
    score_candidate_match,
    segment_compound_word,
)


class DiscoveryResult(BaseModel):
    status: EvidenceStatus
    queries_executed: list[str] = Field(default_factory=list)
    candidate_domains: list[str] = Field(default_factory=list)
    social_urls: list[str] = Field(default_factory=list)
    darpan_hits: list[SearchHit] = Field(default_factory=list)
    vpa_exact_hits: list[SearchHit] = Field(default_factory=list)
    all_hits: list[SearchHit] = Field(default_factory=list)
    error: str | None = None
    retrieved_at: datetime


def _host_from_url(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _is_social_or_aggregator(host: str) -> bool:
    if not host:
        return True
    if host in AGGREGATOR_AND_SOCIAL_HOSTS or f"www.{host}" in AGGREGATOR_AND_SOCIAL_HOSTS:
        return True
    return any(host.endswith(f".{h}") for h in AGGREGATOR_AND_SOCIAL_HOSTS)


class DiscoveryService:
    """Tavily-only Stage 2 web discovery with deterministic Python extraction."""

    def __init__(
        self,
        settings: Settings,
        tavily: TavilyProvider,
        bedrock: BedrockClaudeProvider | None = None,
        cache: CacheManager | None = None,
    ):
        self.settings = settings
        self.tavily = tavily
        self.bedrock = bedrock
        self.cache = cache

    async def discover(self, claim: ParsedUpiClaim) -> DiscoveryResult:
        now = datetime.now(timezone.utc)
        cache_key = f"discovery:{claim.pa.lower()}:{(claim.pn or '').lower()}:{(claim.supplied_campaign_url or '').lower()}"
        if self.cache is not None and (self.settings.tavily_api_key or "").strip():
            entry, is_expired = self.cache.get(cache_key)
            if entry and not is_expired:
                return DiscoveryResult.model_validate(entry.payload)
        initial_queries: list[str] = [f'"{claim.pa}"']
        if claim.pn:
            clean_pn = re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn).strip()
            initial_queries.extend(
                [
                    f'"{clean_pn}" official website India',
                    f'"{clean_pn}" trustee OR secretary OR coordinator OR winter',
                ]
            )
            # When QR 'pn' is an unspaced concatenated string (e.g., AARDANAPAYMENT or
            # AADARANATHEHOMEFORORPHANEDNEEDYST), also add an unquoted segmented query.
            if " " not in clean_pn and len(clean_pn) >= 8:
                all_segs = segment_compound_word(clean_pn)
                meaningful_segs = [s for s in all_segs if len(s) >= 4]
                if len(meaningful_segs) >= 2:
                    initial_queries.append(f"{' '.join(meaningful_segs[:4])} official website India")
                else:
                    segs = [
                        s for s in all_segs
                        if len(s) >= 4 and s not in GENERIC_NON_DISTINCTIVE_WORDS
                    ]
                    if segs:
                        initial_queries.append(f"{' '.join(segs[:3])} official website India")

        batches = await asyncio.gather(*(self.tavily.search(q, max_results=5) for q in initial_queries))
        queries_executed = list(initial_queries)

        candidate_domains: list[str] = []
        social_urls: list[str] = []

        if claim.supplied_campaign_url:
            supplied_host = _host_from_url(claim.supplied_campaign_url)
            if supplied_host and not _is_social_or_aggregator(supplied_host):
                candidate_domains.append(supplied_host)
            elif supplied_host:
                social_urls.append(claim.supplied_campaign_url)

        if all(b.status == EvidenceStatus.UNAVAILABLE for b in batches):
            first_err = next((b.error for b in batches if b.error), "Web discovery unavailable.")
            return DiscoveryResult(
                status=EvidenceStatus.UNAVAILABLE,
                queries_executed=queries_executed,
                candidate_domains=candidate_domains[:4],
                social_urls=social_urls[:6],
                error=first_err,
                retrieved_at=now,
            )

        seen_urls: set[str] = set()
        all_hits: list[SearchHit] = []
        for batch in batches:
            for hit in batch.hits:
                if hit.url not in seen_urls:
                    seen_urls.add(hit.url)
                    all_hits.append(hit)

        # Optional barriered LLM query planner: suggests search strings ONLY,
        # which MUST execute through Tavily and deterministic Python parsing.
        if self.bedrock and self.settings.enable_llm_query_planner and all_hits:
            snippet_ctx = [
                {"title": h.title[:120], "domain": h.domain, "snippet": h.snippet[:240]}
                for h in all_hits[:6]
            ]
            followup_queries = self.bedrock.suggest_followup_queries(claim.pn, claim.pa, snippet_ctx)
            followup_queries = [q for q in followup_queries if q not in queries_executed]
            if followup_queries:
                extra_batches = await asyncio.gather(
                    *(self.tavily.search(q, max_results=4) for q in followup_queries)
                )
                queries_executed.extend(followup_queries)
                for batch in extra_batches:
                    for hit in batch.hits:
                        if hit.url not in seen_urls:
                            seen_urls.add(hit.url)
                            all_hits.append(hit)

        # Python-only deterministic extraction from retrieved results
        darpan_hits: list[SearchHit] = []
        vpa_exact_hits: list[SearchHit] = []
        domain_scores: dict[str, float] = {}

        clean_pn = re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn or "").strip().lower()
        raw_pn_tokens = [t for t in re.findall(r"[a-z0-9]+", clean_pn) if len(t) > 2]
        pn_tokens = list(raw_pn_tokens)
        if len(raw_pn_tokens) == 1 and len(raw_pn_tokens[0]) >= 8:
            segmented_pn = [
                t for t in segment_compound_word(raw_pn_tokens[0])
                if len(t) >= 4 and t not in GENERIC_NON_DISTINCTIVE_WORDS
            ]
            for st in segmented_pn:
                if st not in pn_tokens:
                    pn_tokens.append(st)
        pn_joined = "".join(raw_pn_tokens)
        vpa_local = claim.pa.split("@", 1)[0].lower()
        official_query = f'"{re.sub(r"%(?![0-9A-Fa-f]{2})", " ", claim.pn).strip()}" official website India' if claim.pn else ""

        vpa_pattern = re.compile(re.escape(claim.pa), re.IGNORECASE)
        for hit in all_hits:
            host = _host_from_url(hit.url)
            has_vpa_mention = bool(vpa_pattern.search(hit.snippet) or vpa_pattern.search(hit.title))
            if has_vpa_mention:
                vpa_exact_hits.append(hit)

            if "ngodarpan.gov.in" in host:
                darpan_hits.append(hit)
            elif _is_social_or_aggregator(host):
                if hit.url not in social_urls:
                    social_urls.append(hit.url)
            elif host:
                host_root = host.split(".")[0]
                tok_hits = sum(1 for t in pn_tokens if t in host_root) if pn_tokens else 0
                required_tok_hits = min(2, len(raw_pn_tokens)) if raw_pn_tokens else 1
                fuzzy_host_sim = 0.0
                if len(host_root) >= 5 and host_root not in GENERIC_NON_DISTINCTIVE_WORDS:
                    if clean_pn:
                        fuzzy_host_sim = max(
                            fuzzy_host_sim,
                            score_candidate_match(host_root, clean_pn).similarity,
                        )
                    if len(vpa_local) >= 5:
                        fuzzy_host_sim = max(
                            fuzzy_host_sim,
                            score_candidate_match(host_root, vpa_local).similarity,
                        )
                matches_name_in_domain = bool(
                    (pn_joined and (pn_joined in host_root or host_root in pn_joined))
                    or (pn_tokens and tok_hits >= required_tok_hits)
                    or (len(vpa_local) >= 4 and vpa_local in host_root)
                    or fuzzy_host_sim >= 0.75
                )
                # Only treat a search-discovered domain as a candidate org website if
                # it actually relates to the org/VPA (or was explicitly supplied by user).
                is_user_supplied = bool(claim.supplied_campaign_url and host in candidate_domains)
                if not is_user_supplied and not matches_name_in_domain and not has_vpa_mention:
                    if hit.url not in social_urls:
                        social_urls.append(hit.url)
                    continue

                if host not in candidate_domains:
                    candidate_domains.append(host)
                score = domain_scores.get(host, 0.0) + 1.0
                if official_query and hit.query == official_query:
                    score += 3.0
                if pn_joined and (pn_joined in host_root or host_root in pn_joined):
                    score += 10.0
                else:
                    score += tok_hits * 3.0
                if host.endswith((".org", ".org.in", ".ngo")):
                    score += 1.5
                domain_scores[host] = score

        # User-supplied URL stays first if given; otherwise rank discovered domains by org affinity
        if not claim.supplied_campaign_url and candidate_domains:
            candidate_domains.sort(key=lambda d: domain_scores.get(d, 0.0), reverse=True)

        status = EvidenceStatus.OBSERVED if (all_hits or candidate_domains) else EvidenceStatus.NOT_FOUND
        result = DiscoveryResult(
            status=status,
            queries_executed=queries_executed,
            candidate_domains=candidate_domains[:4],
            social_urls=social_urls[:6],
            darpan_hits=darpan_hits,
            vpa_exact_hits=vpa_exact_hits,
            all_hits=all_hits,
            retrieved_at=now,
        )
        if self.cache is not None and status == EvidenceStatus.OBSERVED:
            self.cache.set(
                cache_key=cache_key,
                evidence_type="tavily_discovery",
                source="tavily",
                original_retrieved_at=now,
                status=status.value,
                evidence_id="ev_discovery_cache",
                payload=result.model_dump(mode="json"),
            )
        return result
