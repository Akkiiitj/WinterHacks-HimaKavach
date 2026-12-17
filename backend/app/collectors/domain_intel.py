import asyncio
from datetime import datetime, timezone
import socket
import ssl
import time
import dns.resolver
import httpx
import whois

from app.collectors.http_safety import SsrfBlockedError, assert_public_host_async, safe_fetch_html
from app.config.settings import Settings
from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus


def _parse_whois_date(raw_date) -> datetime | None:
    if isinstance(raw_date, list):
        raw_date = raw_date[0] if raw_date else None
    if isinstance(raw_date, datetime):
        return raw_date if raw_date.tzinfo else raw_date.replace(tzinfo=timezone.utc)
    return None


def _sync_whois_lookup(domain: str) -> dict:
    w = whois.whois(domain)
    created = _parse_whois_date(getattr(w, "creation_date", None))
    return {
        "creation_date": created.isoformat() if created else None,
        "domain_age_days": max(0, (datetime.now(timezone.utc) - created).days) if created else None,
        "registrar": str(getattr(w, "registrar", "") or "") or None,
    }


def _sync_tls_lookup(domain: str, timeout: float = 4.0) -> dict:
    ctx = ssl.create_default_context()
    with socket.create_connection((domain, 443), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
            cert = ssock.getpeercert()
    not_before = cert.get("notBefore")
    not_after = cert.get("notAfter")
    issuer = dict(x[0] for x in cert.get("issuer", [])) if cert.get("issuer") else {}
    nb_dt = (
        datetime.strptime(not_before, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        if not_before
        else None
    )
    na_dt = (
        datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        if not_after
        else None
    )
    now = datetime.now(timezone.utc)
    tls_valid = bool(nb_dt and na_dt and nb_dt <= now <= na_dt)
    tls_age_days = max(0, (now - nb_dt).days) if nb_dt else None
    return {
        "tls_valid": tls_valid,
        "tls_age_days": tls_age_days,
        "issuer_org": issuer.get("organizationName") or issuer.get("commonName"),
    }


def _sync_dns_lookup(domain: str) -> dict:
    has_mx = False
    has_spf = False
    try:
        mx = dns.resolver.resolve(domain, "MX", lifetime=3.0)
        has_mx = len(mx) > 0
    except Exception:
        pass
    try:
        txt = dns.resolver.resolve(domain, "TXT", lifetime=3.0)
        has_spf = any("v=spf1" in str(r).lower() for r in txt)
    except Exception:
        pass
    return {"has_mx": has_mx, "has_spf": has_spf}


async def _rdap_lookup(domain: str) -> dict:
    """Query standard IETF RDAP JSON when port-43 WHOIS omits or redacts creation_date."""
    try:
        async with httpx.AsyncClient(timeout=5.5, follow_redirects=True) as client:
            resp = await client.get(f"https://rdap.org/domain/{domain}")
        if resp.status_code != 200:
            return {}
        data = resp.json()
        for ev in data.get("events", []):
            if str(ev.get("eventAction", "")).lower() == "registration" and ev.get("eventDate"):
                raw_dt = str(ev["eventDate"]).replace("Z", "+00:00")
                created = datetime.fromisoformat(raw_dt)
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                return {
                    "creation_date": created.isoformat(),
                    "domain_age_days": max(0, (datetime.now(timezone.utc) - created).days),
                    "registrar": "RDAP",
                }
    except Exception:
        pass
    return {}


async def collect_domain_intel(domains: list[str], settings: Settings) -> CollectorOutcome:
    """Collect real WHOIS age, TLS certificate age, DNS MX/SPF, and homepage reachability."""
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    if not domains:
        return CollectorOutcome(
            collector="domain_intel",
            status=EvidenceStatus.MISSING,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            records=[
                EvidenceRecord(
                    evidence_id="ev_domain_missing",
                    collector="domain_intel",
                    signal_key="web_domain",
                    status=EvidenceStatus.MISSING,
                    excerpt="No website URL supplied or discovered for this organisation.",
                    retrieved_at=now,
                    confidence=1.0,
                )
            ],
        )

    target_domain = domains[0].lower().strip()
    try:
        await assert_public_host_async(target_domain)
    except SsrfBlockedError as exc:
        return CollectorOutcome(
            collector="domain_intel",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error=str(exc),
            records=[
                EvidenceRecord(
                    evidence_id="ev_domain_blocked",
                    collector="domain_intel",
                    signal_key="web_domain",
                    status=EvidenceStatus.UNAVAILABLE,
                    source_url=f"https://{target_domain}",
                    excerpt=f"Domain check skipped safely: {exc}",
                    retrieved_at=now,
                    confidence=0.0,
                )
            ],
        )

    async def _safe_whois():
        try:
            return await asyncio.wait_for(asyncio.to_thread(_sync_whois_lookup, target_domain), timeout=3.5)
        except Exception:
            return {"creation_date": None, "domain_age_days": None, "registrar": None}

    async def _safe_tls():
        try:
            return await asyncio.wait_for(asyncio.to_thread(_sync_tls_lookup, target_domain, 3.0), timeout=3.5)
        except Exception:
            return {"tls_valid": False, "tls_age_days": None, "issuer_org": None}

    async def _safe_dns():
        try:
            return await asyncio.wait_for(asyncio.to_thread(_sync_dns_lookup, target_domain), timeout=3.0)
        except Exception:
            return {"has_mx": False, "has_spf": False}

    t_whois = asyncio.create_task(_safe_whois())
    t_rdap = asyncio.create_task(_rdap_lookup(target_domain))
    t_tls = asyncio.create_task(_safe_tls())
    t_dns = asyncio.create_task(_safe_dns())
    t_http = asyncio.create_task(safe_fetch_html(f"https://{target_domain}/", timeout=4.0, max_bytes=65536))

    # Never let a hung port-43 WHOIS thread discard faster RDAP/TLS/HTTP results
    await asyncio.wait({t_whois, t_rdap, t_tls, t_dns, t_http}, timeout=6.5)

    whois_data = t_whois.result() if t_whois.done() and not t_whois.cancelled() and not t_whois.exception() else {"creation_date": None, "domain_age_days": None, "registrar": None}
    rdap_data = t_rdap.result() if t_rdap.done() and not t_rdap.cancelled() and not t_rdap.exception() else {}
    tls_data = t_tls.result() if t_tls.done() and not t_tls.cancelled() and not t_tls.exception() else {"tls_valid": False, "tls_age_days": None, "issuer_org": None}
    dns_data = t_dns.result() if t_dns.done() and not t_dns.cancelled() and not t_dns.exception() else {"has_mx": False, "has_spf": False}
    http_code, _, http_err = t_http.result() if t_http.done() and not t_http.cancelled() and not t_http.exception() else (0, "", "timeout")

    if whois_data.get("domain_age_days") is None and rdap_data.get("domain_age_days") is not None:
        whois_data = {**whois_data, **rdap_data}

    age_days = whois_data.get("domain_age_days")
    tls_valid = tls_data.get("tls_valid", False)

    if age_days is None and not tls_valid and http_code == 0:
        status = EvidenceStatus.UNAVAILABLE
        excerpt = f"Domain telemetry unavailable for {target_domain} ({http_err or 'WHOIS/TLS unreachable'})."
    else:
        status = EvidenceStatus.OBSERVED
        age_str = f"{age_days} days" if age_days is not None else "unknown (WHOIS redacted)"
        excerpt = (
            f"Domain {target_domain}: registration age = {age_str}, "
            f"TLS valid = {tls_valid}, MX/SPF = {dns_data['has_mx']}/{dns_data['has_spf']}, "
            f"HTTP = {http_code or http_err}."
        )

    rec = EvidenceRecord(
        evidence_id="ev_domain_intel",
        collector="domain_intel",
        signal_key="web_domain",
        status=status,
        source_url=f"https://{target_domain}",
        excerpt=excerpt,
        retrieved_at=now,
        confidence=0.9 if age_days is not None else 0.65,
        metadata={
            "domain": target_domain,
            **whois_data,
            **tls_data,
            **dns_data,
            "http_status": http_code,
            "http_error": http_err,
        },
    )
    return CollectorOutcome(
        collector="domain_intel",
        status=status,
        duration_ms=round((time.perf_counter() - t0) * 1000, 2),
        source_count=1 if status == EvidenceStatus.OBSERVED else 0,
        records=[rec],
    )
