"""Unit tests for Stage 2 deterministic legal gate, trust matrix, and attribution formatter."""

import pytest

from app.connectors.base import NormalizedCandidate
from app.services.legal_gate import (
    assign_trust_tier,
    evaluate_candidate,
    format_attribution_text,
    normalize_license,
)


def _raw(
    *,
    platform: str = "wikimedia",
    raw_license: str = "Public domain",
    uploader_name: str = "National Film and Sound Archive",
    categories: list[str] | None = None,
) -> NormalizedCandidate:
    return NormalizedCandidate(
        platform=platform,  # type: ignore[arg-type]
        source_id="clip-1",
        source_url="https://commons.wikimedia.org/wiki/File:Thylacine.webm",
        stream_url="https://upload.wikimedia.org/wikipedia/commons/Thylacine.webm",
        title="Thylacine 1933",
        uploader_name=uploader_name,
        raw_license=raw_license,
        categories=categories or [],
    )


@pytest.mark.parametrize(
    "raw_license",
    [
        "CC BY-NC 4.0",
        "CC BY-NC-SA 3.0",
        "CC BY-ND 4.0",
        "CC BY-NC-ND 2.0",
        "Non-Commercial 1.0",
        "NoDerivs",
        "All Rights Reserved",
        "Fair Use",
        "https://creativecommons.org/licenses/by-nc/4.0/",
        "https://creativecommons.org/licenses/by-nd/4.0/",
        "",
        "Some Unknown Custom License",
    ],
)
def test_legal_gate_rejects_restricted_and_missing_licenses(raw_license: str) -> None:
    """NC, ND, NC-SA, Fair Use, All Rights Reserved, and missing licenses must be RULE_REJECTED."""
    cand = evaluate_candidate(_raw(raw_license=raw_license), commercial_only=True)
    assert cand.pipeline_status == "RULE_REJECTED"
    assert cand.rejection_reason is not None


@pytest.mark.parametrize(
    ("raw_license", "expected"),
    [
        ("Public Domain", "PUBLIC_DOMAIN"),
        ("Public Domain Mark 1.0", "PUBLIC_DOMAIN"),
        ("https://creativecommons.org/publicdomain/mark/1.0/", "PUBLIC_DOMAIN"),
        ("PD-USGov-NASA", "PUBLIC_DOMAIN"),
        ("CC0 1.0", "CC0"),
        ("CC BY 4.0", "CC_BY"),
        ("CC-BY-SA 3.0", "CC_BY"),
        ("https://creativecommons.org/licenses/by/4.0/", "CC_BY"),
        ("Pexels License (Royalty-Free)", "ROYALTY_FREE"),
        ("Pixabay Content License (Royalty-Free)", "ROYALTY_FREE"),
    ],
)
def test_legal_gate_approves_commercial_safe_licenses(
    raw_license: str,
    expected: str,
) -> None:
    """Public Domain, CC0, CC BY, and Royalty-Free licenses pass Stage 2."""
    assert normalize_license(raw_license) == expected
    cand = evaluate_candidate(_raw(raw_license=raw_license), commercial_only=True)
    assert cand.pipeline_status == "NEW"
    assert cand.normalized_license == expected
    assert cand.rejection_reason is None


def test_wikimedia_copyright_warning_category_hard_rejected() -> None:
    """Wikimedia copyright warning categories force RULE_REJECTED even if license says PD."""
    cand = evaluate_candidate(
        _raw(
            raw_license="Public Domain",
            categories=["Animals", "Files with copyright violation warning"],
        ),
        commercial_only=True,
    )
    assert cand.pipeline_status == "RULE_REJECTED"
    assert "warning category" in (cand.rejection_reason or "").lower()


def test_uploader_trust_tier_matrix() -> None:
    """Verify INSTITUTIONAL, VERIFIED_STOCK, and UNKNOWN trust tier assignment."""
    assert assign_trust_tier("wikimedia", "National Film and Sound Archive", "PUBLIC_DOMAIN") == (
        "INSTITUTIONAL"
    )
    assert assign_trust_tier("internet_archive", "Prelinger Archives", "PUBLIC_DOMAIN") == (
        "INSTITUTIONAL"
    )
    assert assign_trust_tier("pexels", "Jane Doe", "ROYALTY_FREE") == "VERIFIED_STOCK"
    assert assign_trust_tier("pixabay", "StockUser", "ROYALTY_FREE") == "VERIFIED_STOCK"
    assert assign_trust_tier("youtube_cc", "RandomUploader123", "CC_BY") == "UNKNOWN"


def test_attribution_formatter_includes_all_four_fields() -> None:
    """Attribution text must cleanly include Title, Author/Creator, Source URL, and License."""
    text = format_attribution_text(
        title="Thylacine 1933 Footage",
        author="National Film and Sound Archive",
        source_url="https://commons.wikimedia.org/wiki/File:Thylacine.webm",
        license_name="Public Domain",
    )
    assert "Title: Thylacine 1933 Footage" in text
    assert "Author / Creator: National Film and Sound Archive" in text
    assert "Source URL: https://commons.wikimedia.org/wiki/File:Thylacine.webm" in text
    assert "License: Public Domain" in text
