import asyncio
import ipaddress
import socket
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx


class SsrfBlockedError(ValueError):
    """Raised when a target host resolves to a non-public IP address."""


def assert_public_host(hostname: str) -> None:
    """Resolve hostname and block loopback, private, link-local, and metadata IPs."""
    if not hostname:
        raise SsrfBlockedError("Empty hostname.")
    clean = hostname.strip().lower()
    if clean in {"localhost", "metadata.google.internal"}:
        raise SsrfBlockedError(f"Blocked internal hostname: {clean}")

    try:
        infos = socket.getaddrinfo(clean, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SsrfBlockedError(f"DNS resolution failed for {clean}") from exc

    if not infos:
        raise SsrfBlockedError(f"No IP addresses resolved for {clean}")

    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise SsrfBlockedError(f"Blocked non-public IP {ip_str} for {clean}")


async def assert_public_host_async(hostname: str) -> None:
    """Non-blocking wrapper around assert_public_host so DNS doesn't stall the event loop."""
    await asyncio.to_thread(assert_public_host, hostname)


async def check_robots_allowed(base_url: str, paths: list[str], timeout: float = 2.0) -> dict[str, bool]:
    """Fetch robots.txt and return per-path permission booleans."""
    parsed = urlparse(base_url)
    await assert_public_host_async(parsed.hostname or "")
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.get(robots_url, headers={"User-Agent": "WinterGuardVerifier/1.1"})
        if resp.status_code == 200 and resp.text:
            rp.parse(resp.text.splitlines())
            return {p: rp.can_fetch("WinterGuardVerifier", p) for p in paths}
    except Exception:
        pass
    return {p: True for p in paths}


async def safe_fetch_html(
    url: str,
    timeout: float = 4.0,
    max_bytes: int = 524_288,
) -> tuple[int, str, str | None]:
    """Fetch a public HTTP/HTTPS page with SSRF validation and byte caps.

    Returns: (status_code, html_text, error_reason)
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return 0, "", "invalid_url"

    try:
        await assert_public_host_async(parsed.hostname)
    except SsrfBlockedError as exc:
        return 0, "", str(exc)

    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; WinterGuardVerifier/1.1; +https://github.com/winterguard-upi)",
        "Accept": "text/html,application/xhtml+xml",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, max_redirects=3) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                final_host = resp.url.host or ""
                try:
                    await assert_public_host_async(final_host)
                except SsrfBlockedError as exc:
                    return 0, "", str(exc)

                if resp.status_code in {401, 403, 429, 503}:
                    return resp.status_code, "", f"http_blocked_{resp.status_code}"
                if resp.status_code >= 400:
                    return resp.status_code, "", f"http_error_{resp.status_code}"

                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and "html" not in ctype and "text" not in ctype and "xml" not in ctype:
                    return resp.status_code, "", f"unsupported_content_type:{ctype}"

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        chunks.append(chunk[: max_bytes - (total - len(chunk))])
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
                encoding = resp.encoding or "utf-8"
                return resp.status_code, raw.decode(encoding, errors="replace"), None
    except httpx.TimeoutException:
        return 0, "", "timeout"
    except Exception as exc:
        return 0, "", f"fetch_error:{type(exc).__name__}"


async def safe_fetch_bytes(
    url: str,
    timeout: float = 3.0,
    max_bytes: int = 1_048_576,
) -> bytes | None:
    """Fetch a small public image asset with SSRF validation and byte caps."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    try:
        await assert_public_host_async(parsed.hostname)
    except SsrfBlockedError:
        return None

    headers = {"User-Agent": "Mozilla/5.0 (compatible; WinterGuardVerifier/1.1)"}
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, max_redirects=3) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code != 200:
                    return None
                try:
                    await assert_public_host_async(resp.url.host or "")
                except SsrfBlockedError:
                    return None
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and not ctype.startswith("image/"):
                    return None
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        return None
                    chunks.append(chunk)
                return b"".join(chunks)
    except Exception:
        return None
