import asyncio
from datetime import datetime, timezone
import re
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup

from app.collectors.http_safety import check_robots_allowed, safe_fetch_bytes, safe_fetch_html
from app.config.settings import Settings
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus
from app.providers.tavily_provider import TavilyProvider
from app.services.qr_extractor import decode_qr_bytes, parse_upi_uri

VPA_EXTRACT_RE = re.compile(r"\b([a-zA-Z0-9._-]{2,64}@[a-zA-Z0-9]{2,24})\b(?!\.[a-zA-Z0-9-])")
DARPAN_ID_RE = re.compile(r"\b([A-Z]{2}/\d{4}/\d{5,8})\b")
TAX_80G_RE = re.compile(r"\b(80\s?G|12\s?A[AB]?)\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+91[\-\s]?)?[6-9]\d{9}\b")
ROLE_PERSON_RE = re.compile(
    r"(?:trustee|secretary|president|treasurer|founder|coordinator|director)\s*[:\-–]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})"
)

BOUNDED_PATHS = ["/", "/donate", "/give", "/support", "/ways-to-give", "/winter-drive", "/contact", "/about"]
EMAIL_PROVIDER_TLDS = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "protonmail.com", "icloud.com"}
EMAIL_PROVIDER_HOSTS = {"gmail", "yahoo", "outlook", "hotmail", "protonmail", "icloud"}


def _extract_vpas(text: str) -> list[str]:
    vpas: list[str] = []
    for match in VPA_EXTRACT_RE.findall(text):
        lower = match.lower()
        _, domain_part = lower.split("@", 1)
        # Exclude standard email domains (anything with a dot in suffix or common email host is an email, not a UPI handle)
        if "." in domain_part or domain_part in EMAIL_PROVIDER_HOSTS or lower in EMAIL_PROVIDER_TLDS:
            continue
        if lower not in vpas:
            vpas.append(lower)
    return vpas


def _extract_signals_from_text(text: str) -> dict:
    return {
        "vpas": _extract_vpas(text),
        "darpan_ids": list(dict.fromkeys(DARPAN_ID_RE.findall(text))),
        "tax_mentions": list(dict.fromkeys(m.upper().replace(" ", "") for m in TAX_80G_RE.findall(text))),
        "phones": list(dict.fromkeys(PHONE_RE.findall(text)))[:5],
        "people": list(dict.fromkeys(ROLE_PERSON_RE.findall(text)))[:8],
    }


async def collect_web_crosslink(
    domains: list[str],
    claimed_vpa: str,
    settings: Settings,
    tavily: TavilyProvider | None = None,
) -> CollectorOutcome:
    """Crawl permitted bounded pages on the candidate domain and cross-check VPAs & IDs."""
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    if not domains:
        return CollectorOutcome(
            collector="web_crosslink",
            status=EvidenceStatus.MISSING,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            records=[
                EvidenceRecord(
                    evidence_id="ev_crosslink_missing",
                    collector="web_crosslink",
                    signal_key="payment_consistency",
                    status=EvidenceStatus.MISSING,
                    excerpt="No candidate domain available for website cross-linking.",
                    retrieved_at=now,
                    confidence=1.0,
                )
            ],
        )

    domain = domains[0].lower().strip()
    base_url = f"https://{domain}"
    paths = BOUNDED_PATHS[: settings.max_pages_per_domain]

    try:
        robots_map = await check_robots_allowed(base_url, paths)
    except Exception as exc:
        return CollectorOutcome(
            collector="web_crosslink",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=str(exc),
            records=[
                EvidenceRecord(
                    evidence_id="ev_crosslink_unavail",
                    collector="web_crosslink",
                    signal_key="payment_consistency",
                    status=EvidenceStatus.UNAVAILABLE,
                    source_url=base_url,
                    excerpt=f"Website cross-link skipped safely: {exc}",
                    retrieved_at=now,
                )
            ],
        )

    allowed_paths = [p for p in paths if robots_map.get(p, True)]
    primary_paths = [p for p in allowed_paths if p in {"/", "/donate", "/give"}]
    secondary_paths = [p for p in allowed_paths if p not in {"/", "/donate", "/give"}]

    pages_fetched = 0
    blocked_or_js_spa = False
    combined_vpas: list[str] = []
    combined_darpan: list[str] = []
    combined_tax: list[str] = []
    combined_people: list[str] = []
    records: list[EvidenceRecord] = []
    candidate_qr_imgs: list[tuple[str, str]] = []  # (page_url, img_url)

    def _consume_pages(paths_batch: list[str], results_batch: list[tuple[int, str, str | None]], offset: int) -> None:
        nonlocal pages_fetched, blocked_or_js_spa
        for idx, (path, (code, html, err)) in enumerate(zip(paths_batch, results_batch), start=offset):
            url = f"{base_url}{path}"
            if code in {401, 403, 429, 503} or (err and "blocked" in err):
                blocked_or_js_spa = True
                continue
            if not html:
                continue

            pages_fetched += 1
            soup = BeautifulSoup(html, "html.parser")
            visible_text = soup.get_text(" ", strip=True)
            if len(visible_text) < 180 and "<script" in html.lower():
                blocked_or_js_spa = True

            if len(candidate_qr_imgs) < 3:
                for img in soup.find_all("img", src=True):
                    src = str(img.get("src") or "").strip()
                    alt = str(img.get("alt") or "").lower()
                    src_l = src.lower()
                    if not src or src_l.startswith("data:") or src_l.endswith(".svg"):
                        continue
                    if any(k in src_l or k in alt for k in ("qr", "upi", "scan", "pay", "donate")):
                        abs_img = urljoin(url, src)
                        if abs_img not in {u for _, u in candidate_qr_imgs}:
                            candidate_qr_imgs.append((url, abs_img))
                            if len(candidate_qr_imgs) >= 3:
                                break

            extracted = _extract_signals_from_text(visible_text)
            for v in extracted["vpas"]:
                if v not in combined_vpas:
                    combined_vpas.append(v)
            for d in extracted["darpan_ids"]:
                if d not in combined_darpan:
                    combined_darpan.append(d)
            for t in extracted["tax_mentions"]:
                if t not in combined_tax:
                    combined_tax.append(t)
            for p in extracted["people"]:
                if p not in combined_people:
                    combined_people.append(p)

            if extracted["vpas"] or extracted["darpan_ids"] or extracted["people"]:
                records.append(
                    EvidenceRecord(
                        evidence_id=f"ev_site_{idx}",
                        collector="web_crosslink",
                        signal_key="payment_consistency",
                        status=EvidenceStatus.OBSERVED,
                        source_url=url,
                        excerpt=(
                            f"Scanned {url}: VPAs={extracted['vpas'] or 'none'}, "
                            f"Darpan={extracted['darpan_ids'] or 'none'}, "
                            f"Tax={extracted['tax_mentions'] or 'none'}, "
                            f"Named roles={extracted['people'] or 'none'}."
                        ),
                        retrieved_at=now,
                        confidence=0.9,
                        metadata={"url": url, **extracted},
                    )
                )

    # Phase 1: fast core paths (/, /donate, /give)
    if primary_paths:
        res1 = await asyncio.gather(
            *(
                safe_fetch_html(
                    f"{base_url}{path}",
                    timeout=max(settings.collector_timeout_seconds, 7.0),
                    max_bytes=settings.max_fetch_bytes,
                )
                for path in primary_paths
            )
        )
        _consume_pages(primary_paths, res1, offset=0)

    # Phase 2: only fetch secondary paths if QR VPA wasn't already matched in Phase 1
    if secondary_paths and claimed_vpa.lower() not in combined_vpas:
        res2 = await asyncio.gather(
            *(
                safe_fetch_html(
                    f"{base_url}{path}",
                    timeout=max(settings.collector_timeout_seconds, 6.0),
                    max_bytes=settings.max_fetch_bytes,
                )
                for path in secondary_paths
            )
        )
        _consume_pages(secondary_paths, res2, offset=len(primary_paths))

    # Decode bounded QR-like <img> assets found on official pages (e.g., /donate QR images)
    if candidate_qr_imgs and claimed_vpa.lower() not in combined_vpas:
        img_blobs = await asyncio.gather(
            *(safe_fetch_bytes(img_url, timeout=2.5) for _, img_url in candidate_qr_imgs)
        )
        for q_idx, ((page_url, img_url), blob) in enumerate(zip(candidate_qr_imgs, img_blobs)):
            if not blob:
                continue
            try:
                raw_qr = decode_qr_bytes(blob, settings)
                parsed_qr = parse_upi_uri(raw_qr)
                if parsed_qr.pa not in combined_vpas:
                    combined_vpas.append(parsed_qr.pa)
                records.append(
                    EvidenceRecord(
                        evidence_id=f"ev_site_qr_{q_idx}",
                        collector="web_crosslink",
                        signal_key="payment_consistency",
                        status=EvidenceStatus.OBSERVED,
                        source_url=page_url,
                        excerpt=f"Decoded UPI QR image ({img_url}) on {page_url}: pa='{parsed_qr.pa}'.",
                        retrieved_at=now,
                        confidence=0.92,
                        metadata={"url": page_url, "img_url": img_url, "vpas": [parsed_qr.pa]},
                    )
                )
            except Exception:
                continue

    # If direct fetch was blocked by Cloudflare/robots/JS SPA, use Tavily site: search (never Playwright bloat)
    if (blocked_or_js_spa or not allowed_paths or pages_fetched == 0) and tavily is not None:
        batch = await tavily.search(f"site:{domain} donate OR upi OR darpan OR 80G", max_results=5)
        if batch.status == EvidenceStatus.OBSERVED:
            for j, hit in enumerate(batch.hits):
                extracted = _extract_signals_from_text(f"{hit.title} {hit.snippet}")
                for v in extracted["vpas"]:
                    if v not in combined_vpas:
                        combined_vpas.append(v)
                for d in extracted["darpan_ids"]:
                    if d not in combined_darpan:
                        combined_darpan.append(d)
                for t in extracted["tax_mentions"]:
                    if t not in combined_tax:
                        combined_tax.append(t)
                for p in extracted["people"]:
                    if p not in combined_people:
                        combined_people.append(p)
                records.append(
                    EvidenceRecord(
                        evidence_id=f"ev_site_idx_{j}",
                        collector="web_crosslink",
                        signal_key="payment_consistency",
                        status=EvidenceStatus.OBSERVED,
                        source_url=hit.url,
                        excerpt=f"Indexed snippet for {hit.url}: {hit.snippet[:220]}",
                        retrieved_at=hit.retrieved_at,
                        confidence=0.75,
                        metadata={"url": hit.url, **extracted, "via_search_index": True},
                    )
                )

    if pages_fetched == 0 and not records:
        reason = (
            "robots.txt disallowed paths"
            if not allowed_paths
            else "Site unreachable or blocked automated access (Cloudflare/403/timeout)"
        )
        return CollectorOutcome(
            collector="web_crosslink",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=reason,
            records=[
                EvidenceRecord(
                    evidence_id="ev_crosslink_unavail",
                    collector="web_crosslink",
                    signal_key="payment_consistency",
                    status=EvidenceStatus.UNAVAILABLE,
                    source_url=base_url,
                    excerpt=f"Website scan unavailable for {domain}: {reason}.",
                    retrieved_at=now,
                    confidence=0.0,
                    metadata={"domain": domain, "blocked_or_js_spa": blocked_or_js_spa},
                )
            ],
        )

    vpa_match = claimed_vpa.lower() in combined_vpas
    if not records:
        records.append(
            EvidenceRecord(
                evidence_id="ev_crosslink_clean_no_vpa",
                collector="web_crosslink",
                signal_key="payment_consistency",
                status=EvidenceStatus.NOT_FOUND,
                source_url=base_url,
                excerpt=f"Scanned {pages_fetched} permitted page(s) on {domain}; no UPI VPAs were published.",
                retrieved_at=now,
                confidence=0.85,
                metadata={
                    "domain": domain,
                    "pages_fetched": pages_fetched,
                    "site_vpas": combined_vpas,
                    "vpa_match": False,
                    "darpan_ids": combined_darpan,
                    "tax_mentions": combined_tax,
                    "people": combined_people,
                },
            )
        )
    else:
        records.append(
            EvidenceRecord(
                evidence_id="ev_crosslink_summary",
                collector="web_crosslink",
                signal_key="payment_consistency",
                status=EvidenceStatus.OBSERVED if vpa_match or combined_vpas else EvidenceStatus.NOT_FOUND,
                source_url=base_url,
                excerpt=(
                    f"Cross-linked {domain} ({pages_fetched} pages): site VPAs = {combined_vpas or 'none'}; "
                    f"QR VPA '{claimed_vpa}' match = {vpa_match}."
                ),
                retrieved_at=now,
                confidence=0.9,
                metadata={
                    "domain": domain,
                    "pages_fetched": pages_fetched,
                    "site_vpas": combined_vpas,
                    "vpa_match": vpa_match,
                    "darpan_ids": combined_darpan,
                    "tax_mentions": combined_tax,
                    "people": combined_people,
                },
            )
        )

    return CollectorOutcome(
        collector="web_crosslink",
        status=EvidenceStatus.OBSERVED,
        duration_ms=round((time.perf_counter() - t0) * 1000, 2),
        source_count=pages_fetched,
        records=records,
    )
