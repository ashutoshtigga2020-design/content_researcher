"""Deterministic commercial license filter, uploader trust matrix, and attribution formatter."""

import re

from app.connectors.base import NormalizedCandidate
from app.models.candidate import NormalizedLicense, TrustTier, VideoCandidate

INSTITUTIONAL_UPLOADER_ALLOWLIST: tuple[str, ...] = (
    "national film and sound archive",
    "nfsa",
    "prelinger archives",
    "smithsonian",
    "library of congress",
    "nasa",
    "noaa",
    "u.s. fish and wildlife",
    "us fish and wildlife",
    "national archives",
    "nara",
    "british pathé",
    "british pathe",
    "wikimedia commons",
    "internet archive",
    "wellcome collection",
    "biodiversity heritage library",
    "museum",
    "university",
    ".gov",
)

WIKIMEDIA_COPYRIGHT_WARNING_PATTERNS: tuple[str, ...] = (
    "copyright violation",
    "copyvio",
    "deletion request",
    "files for deletion",
    "speedy deletion",
    "non-free",
    "fair use",
    "no permission",
    "missing permission",
    "unknown copyright",
    "disputed copyright",
    "copyrighted",
)

_RESTRICTED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bby-nc\b", re.IGNORECASE),
    re.compile(r"\bnc-sa\b", re.IGNORECASE),
    re.compile(r"\bnc-nd\b", re.IGNORECASE),
    re.compile(r"\bby-nd\b", re.IGNORECASE),
    re.compile(r"\bnc\b", re.IGNORECASE),
    re.compile(r"\bnd\b", re.IGNORECASE),
    re.compile(r"non-?commercial", re.IGNORECASE),
    re.compile(r"no-?deriv", re.IGNORECASE),
    re.compile(r"no\s+derivatives", re.IGNORECASE),
    re.compile(r"all\s+rights\s+reserved", re.IGNORECASE),
    re.compile(r"fair\s+use", re.IGNORECASE),
    re.compile(r"copyrighted", re.IGNORECASE),
    re.compile(r"©"),
)


def has_wikimedia_copyright_warning(categories: list[str]) -> str | None:
    """Return the first offending Wikimedia category indicating a copyright/deletion issue."""
    for category in categories:
        lowered = category.lower()
        for pattern in WIKIMEDIA_COPYRIGHT_WARNING_PATTERNS:
            if pattern in lowered:
                return category
    return None


def normalize_license(raw_license: str) -> NormalizedLicense:
    """Parse a raw license string into a canonical NormalizedLicense.

    NC, ND, Non-Commercial, NoDerivs, All Rights Reserved, and Fair Use are ALWAYS
    classified as `RESTRICTED` before checking permissive patterns.
    """
    cleaned = raw_license.strip()
    if not cleaned:
        return "UNKNOWN"

    for pattern in _RESTRICTED_PATTERNS:
        if pattern.search(cleaned):
            return "RESTRICTED"

    lowered = cleaned.lower()

    if any(
        token in lowered
        for token in (
            "public domain",
            "publicdomain",
            "pd-us",
            "pd-old",
            "pd-self",
            "pd/",
            "pdm",
            "no known copyright",
            "usgov",
        )
    ):
        return "PUBLIC_DOMAIN"

    if any(token in lowered for token in ("cc0", "cc-0", "cc zero", "creative commons zero")):
        return "CC0"

    if any(
        token in lowered
        for token in (
            "cc by",
            "cc-by",
            "creativecommons.org/licenses/by",
            "attribution",
        )
    ):
        return "CC_BY"

    if any(
        token in lowered
        for token in ("royalty-free", "royalty free", "pexels license", "pixabay")
    ):
        return "ROYALTY_FREE"

    return "UNKNOWN"


def assign_trust_tier(
    platform: str,
    uploader_name: str,
    normalized_license: NormalizedLicense,
) -> TrustTier:
    """Assign Uploader Trust Tier (`INSTITUTIONAL`, `VERIFIED_STOCK`, or `UNKNOWN`)."""
    if platform in ("pexels", "pixabay"):
        return "VERIFIED_STOCK"

    lowered_uploader = uploader_name.strip().lower()
    if any(token in lowered_uploader for token in INSTITUTIONAL_UPLOADER_ALLOWLIST):
        return "INSTITUTIONAL"

    if platform == "wikimedia" and normalized_license in ("PUBLIC_DOMAIN", "CC0"):
        return "INSTITUTIONAL"

    return "UNKNOWN"


def format_attribution_text(
    *,
    title: str,
    author: str,
    source_url: str,
    license_name: str,
) -> str:
    """Format baseline 4-field YouTube-compliant attribution text."""
    safe_author = author.strip() or "Unknown Creator"
    safe_license = license_name.strip() or "Unknown License"
    return (
        f"Title: {title.strip()}\n"
        f"Author / Creator: {safe_author}\n"
        f"Source URL: {source_url.strip()}\n"
        f"License: {safe_license}"
    )


def evaluate_candidate(
    raw: NormalizedCandidate,
    *,
    commercial_only: bool = True,
) -> VideoCandidate:
    """Run Stage 2 deterministic legal gate and trust matrix on a NormalizedCandidate."""
    normalized_license = normalize_license(raw.raw_license)
    trust_tier = assign_trust_tier(raw.platform, raw.uploader_name, normalized_license)
    attribution = format_attribution_text(
        title=raw.title,
        author=raw.uploader_name,
        source_url=raw.source_url,
        license_name=raw.raw_license or normalized_license,
    )

    rejection_reason: str | None = None
    warning_cat = has_wikimedia_copyright_warning(raw.categories)
    if warning_cat is not None:
        rejection_reason = f"Wikimedia copyright/deletion warning category: {warning_cat}"
    elif commercial_only:
        if normalized_license == "RESTRICTED":
            rejection_reason = (
                f"Restricted non-commercial or no-derivatives license: {raw.raw_license}"
            )
        elif normalized_license == "UNKNOWN":
            rejection_reason = (
                f"Missing or unrecognized commercial license: {raw.raw_license or '<empty>'}"
            )

    pipeline_status = "RULE_REJECTED" if rejection_reason else "NEW"

    return VideoCandidate(
        platform=raw.platform,
        source_id=raw.source_id,
        source_url=raw.source_url,
        stream_url=raw.stream_url,
        thumbnail_url=raw.thumbnail_url,
        title=raw.title,
        description=raw.description,
        uploader_name=raw.uploader_name,
        uploader_url=raw.uploader_url,
        uploader_trust_tier=trust_tier,
        raw_license=raw.raw_license,
        normalized_license=normalized_license,
        duration_sec=raw.duration_sec,
        width=raw.width,
        height=raw.height,
        pipeline_status=pipeline_status,  # type: ignore[arg-type]
        rejection_reason=rejection_reason,
        attribution_text=attribution,
    )
