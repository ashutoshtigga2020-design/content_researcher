"""Live open-archive smoke test hitting real Wikimedia Commons and Internet Archive APIs."""

import pytest

from app.connectors.internet_archive import InternetArchiveConnector
from app.connectors.wikimedia import WikimediaConnector
from app.core.config import Settings
from app.services.legal_gate import evaluate_candidate


@pytest.mark.live
async def test_live_open_archive_thylacine_smoke(test_settings: Settings) -> None:
    """Query real Wikimedia Commons + Internet Archive for Thylacinus cynocephalus / thylacine."""
    wm = WikimediaConnector(test_settings)
    ia = InternetArchiveConnector(test_settings)

    wm_raw = await wm.search("Thylacinus cynocephalus", limit=10)
    ia_raw = await ia.search("Thylacinus cynocephalus OR thylacine", limit=10)

    combined = wm_raw + ia_raw
    assert len(combined) >= 1, "Expected >= 1 video from real Wikimedia Commons or Internet Archive"

    approved = [
        evaluate_candidate(item, commercial_only=True)
        for item in combined
    ]
    pd_approved = [
        c
        for c in approved
        if c.pipeline_status == "NEW"
        and c.normalized_license in ("PUBLIC_DOMAIN", "CC0", "CC_BY")
    ]
    assert len(pd_approved) >= 1, (
        "Expected >= 1 authentic Public Domain / CC video passing Stage 2 legal gate"
    )
