"""Internet Archive movies connector with metadata stream URL resolution."""

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.connectors.base import AsyncRateLimiter, BaseConnector, NormalizedCandidate
from app.core.config import Settings
from app.models.job import Orientation, SourcePlatform

logger = logging.getLogger(__name__)

IA_SEARCH_URL = "https://archive.org/advancedsearch.php"
IA_METADATA_URL = "https://archive.org/metadata/{identifier}"
PREFERRED_FORMATS = (".mp4", ".ogv", ".webm", ".mov")
_IA_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "archival",
        "footage",
        "public",
        "domain",
        "video",
        "clip",
        "film",
    }
)
_IA_LICENSE_FILTER = (
    "mediatype:movies AND "
    "(licenseurl:*publicdomain* OR "
    "(licenseurl:*creativecommons* AND licenseurl:*by* "
    "AND NOT licenseurl:*nc* AND NOT licenseurl:*nd*))"
)


def _build_or_fallback_query(query: str) -> str | None:
    """Build a broader OR query across significant tokens when strict AND search finds 0 docs."""
    tokens = [
        "".join(ch for ch in part if ch.isalnum())
        for part in query.split()
    ]
    significant = [
        t for t in tokens if len(t) >= 3 and t.lower() not in _IA_STOPWORDS
    ]
    if len(significant) < 2:
        return None
    return " OR ".join(dict.fromkeys(significant))


def _as_str(value: Any) -> str:
    """Safely convert Internet Archive string-or-list metadata fields into a string."""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value if v)
    if value is None:
        return ""
    return str(value)


def _pick_playable_file(
    identifier: str,
    files: list[dict[str, Any]],
) -> tuple[str | None, float | None, int | None, int | None]:
    """Select best playable video stream from IA metadata `files` list."""
    best_rank = len(PREFERRED_FORMATS) + 1
    chosen: dict[str, Any] | None = None

    for entry in files:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "")
        lower = name.lower()
        for rank, ext in enumerate(PREFERRED_FORMATS):
            if lower.endswith(ext) and rank < best_rank:
                best_rank = rank
                chosen = entry
                break

    if chosen is None:
        return None, None, None, None

    file_name = str(chosen["name"])
    stream_url = f"https://archive.org/download/{quote(identifier)}/{quote(file_name)}"

    duration_sec: float | None = None
    raw_len = chosen.get("length")
    if raw_len is not None:
        try:
            duration_sec = float(raw_len)
        except (TypeError, ValueError):
            duration_sec = None

    width = int(chosen["width"]) if str(chosen.get("width", "")).isdigit() else None
    height = int(chosen["height"]) if str(chosen.get("height", "")).isdigit() else None
    return stream_url, duration_sec, width, height


class InternetArchiveConnector(BaseConnector):
    """Searches Internet Archive `mediatype:movies` filtered to PD / CC-BY licenses."""

    platform: SourcePlatform = "internet_archive"

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._limiter = AsyncRateLimiter(min_interval_sec=0.2)

    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 20,
    ) -> list[NormalizedCandidate]:
        """Search Internet Archive for PD/CC-BY movies and resolve playable stream URLs."""
        await self._limiter.acquire()
        ia_query = f"({query}) AND {_IA_LICENSE_FILTER}"

        def _build_params(q_str: str) -> list[tuple[str, str | int]]:
            return [
                ("q", q_str),
                ("output", "json"),
                ("rows", min(max(limit, 1), 50)),
                ("page", 1),
                ("fl[]", "identifier"),
                ("fl[]", "title"),
                ("fl[]", "description"),
                ("fl[]", "creator"),
                ("fl[]", "licenseurl"),
            ]

        headers = {"User-Agent": self._settings.wikimedia_user_agent}

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=20.0)
        try:
            resp = await client.get(IA_SEARCH_URL, params=_build_params(ia_query), headers=headers)
            resp.raise_for_status()
            data = resp.json()
            docs = data.get("response", {}).get("docs", [])
            if isinstance(docs, list) and not docs:
                or_clause = _build_or_fallback_query(query)
                if or_clause:
                    fallback_q = f"({or_clause}) AND {_IA_LICENSE_FILTER}"
                    fb_resp = await client.get(
                        IA_SEARCH_URL, params=_build_params(fallback_q), headers=headers
                    )
                    fb_resp.raise_for_status()
                    docs = fb_resp.json().get("response", {}).get("docs", [])
            if not isinstance(docs, list):
                return []

            sem = asyncio.Semaphore(5)

            async def resolve_doc(doc: dict[str, Any]) -> NormalizedCandidate | None:
                identifier = str(doc.get("identifier") or "").strip()
                if not identifier:
                    return None
                async with sem:
                    stream_url: str | None = None
                    duration_sec: float | None = None
                    width: int | None = None
                    height: int | None = None
                    meta_creator = _as_str(doc.get("creator"))
                    meta_license = _as_str(doc.get("licenseurl"))
                    try:
                        m_resp = await client.get(
                            IA_METADATA_URL.format(identifier=quote(identifier)),
                            headers=headers,
                        )
                        m_resp.raise_for_status()
                        m_data = m_resp.json()
                        files = m_data.get("files", [])
                        if isinstance(files, list):
                            stream_url, duration_sec, width, height = _pick_playable_file(
                                identifier, files
                            )
                        metadata = m_data.get("metadata", {})
                        if isinstance(metadata, dict):
                            meta_creator = meta_creator or _as_str(metadata.get("creator"))
                            meta_license = meta_license or _as_str(metadata.get("licenseurl"))
                    except Exception as exc:
                        logger.warning(
                            "Internet Archive metadata lookup failed for %s: %s",
                            identifier,
                            exc,
                        )

                    if orientation == "landscape" and width and height and width < height:
                        return None
                    if orientation == "vertical" and width and height and height <= width:
                        return None

                    return NormalizedCandidate(
                        platform="internet_archive",
                        source_id=identifier,
                        source_url=f"https://archive.org/details/{quote(identifier)}",
                        stream_url=stream_url,
                        thumbnail_url=f"https://archive.org/services/img/{quote(identifier)}",
                        title=_as_str(doc.get("title")) or identifier,
                        description=_as_str(doc.get("description")),
                        uploader_name=meta_creator or "Internet Archive",
                        uploader_url=f"https://archive.org/details/{quote(identifier)}",
                        raw_license=meta_license,
                        duration_sec=duration_sec,
                        width=width,
                        height=height,
                    )

            resolved = await asyncio.gather(*(resolve_doc(d) for d in docs if isinstance(d, dict)))
            return [item for item in resolved if item is not None]
        except Exception as exc:
            logger.warning("Internet Archive search failed for query=%r: %s", query, exc)
            return []
        finally:
            if close_client:
                await client.aclose()
