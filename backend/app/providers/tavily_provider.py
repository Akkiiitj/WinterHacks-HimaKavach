from datetime import datetime, timezone
import httpx
from pydantic import BaseModel, Field

from app.config.settings import Settings
from app.models.evidence import EvidenceStatus


class SearchHit(BaseModel):
    query: str
    title: str
    url: str
    domain: str
    snippet: str
    retrieved_at: datetime


class SearchResultBatch(BaseModel):
    status: EvidenceStatus
    provider: str = "tavily"
    hits: list[SearchHit] = Field(default_factory=list)
    error: str | None = None


def _extract_domain(url: str) -> str:
    try:
        host = httpx.URL(url).host.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


class TavilyProvider:
    """Sole V1 web-search provider. Never falls back silently to another provider."""

    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def search(self, query: str, max_results: int = 5) -> SearchResultBatch:
        api_key = (self.settings.tavily_api_key or "").strip()
        if not api_key:
            return SearchResultBatch(
                status=EvidenceStatus.UNAVAILABLE,
                error="TAVILY_API_KEY is not configured; web discovery unavailable.",
            )

        payload = {
            "api_key": api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": max_results,
            "include_answer": False,
            "include_raw_content": False,
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.tavily_timeout_seconds) as client:
                resp = await client.post(self.ENDPOINT, json=payload)
            if resp.status_code != 200:
                return SearchResultBatch(
                    status=EvidenceStatus.UNAVAILABLE,
                    error=f"Tavily API returned HTTP {resp.status_code}.",
                )
            data = resp.json()
            now = datetime.now(timezone.utc)
            hits: list[SearchHit] = []
            for item in data.get("results", []):
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                hits.append(
                    SearchHit(
                        query=query,
                        title=str(item.get("title") or "").strip(),
                        url=url,
                        domain=_extract_domain(url),
                        snippet=str(item.get("content") or "").strip(),
                        retrieved_at=now,
                    )
                )
            status = EvidenceStatus.OBSERVED if hits else EvidenceStatus.NOT_FOUND
            return SearchResultBatch(status=status, hits=hits)
        except httpx.TimeoutException:
            return SearchResultBatch(
                status=EvidenceStatus.UNAVAILABLE,
                error=f"Tavily search timed out after {self.settings.tavily_timeout_seconds}s.",
            )
        except Exception as exc:
            return SearchResultBatch(
                status=EvidenceStatus.UNAVAILABLE,
                error=f"Tavily search error: {type(exc).__name__}",
            )
