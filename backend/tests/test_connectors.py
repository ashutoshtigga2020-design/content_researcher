"""Unit & integration tests for all connectors using respx mocks and real MongoDB cache."""

import httpx
import respx

from app.connectors.internet_archive import IA_SEARCH_URL, InternetArchiveConnector
from app.connectors.pexels_pixabay import (
    PEXELS_VIDEO_SEARCH_URL,
    PIXABAY_VIDEO_SEARCH_URL,
    PexelsConnector,
    PixabayConnector,
)
from app.connectors.query_expander import expand_topic_queries
from app.connectors.wikimedia import WIKIMEDIA_API_URL, WikimediaConnector
from app.connectors.youtube_cc import (
    YOUTUBE_SEARCH_URL,
    YOUTUBE_VIDEOS_URL,
    YouTubeCCConnector,
)
from app.core.config import Settings
from app.core.db import DatabaseManager


def test_query_expander_adds_scientific_and_archival_queries() -> None:
    """Topic expansion maps Tasmanian tiger to Thylacinus cynocephalus + archival queries."""
    queries = expand_topic_queries("Tasmanian tiger", max_queries=4)
    assert queries[0] == "Tasmanian tiger"
    assert "Thylacinus cynocephalus" in queries
    assert len(queries) <= 4


@respx.mock
async def test_wikimedia_connector_parses_extmetadata_and_filters_non_video(
    test_settings: Settings,
) -> None:
    """Wikimedia connector keeps only video MIME items and strips HTML from extmetadata."""
    respx.get(WIKIMEDIA_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "query": {
                    "pages": {
                        "101": {
                            "pageid": 101,
                            "title": "File:Thylacine_1933.webm",
                            "imageinfo": [
                                {
                                    "url": "https://upload.wikimedia.org/Thylacine_1933.webm",
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Thylacine_1933.webm",
                                    "thumburl": "https://upload.wikimedia.org/thumb.jpg",
                                    "mime": "video/webm",
                                    "width": 1280,
                                    "height": 720,
                                    "duration": 22.5,
                                    "extmetadata": {
                                        "LicenseShortName": {"value": "Public domain"},
                                        "Artist": {"value": "<a href='#'>NFSA Australia</a>"},
                                        "ImageDescription": {"value": "<b>Last known footage</b>"},
                                        "Categories": {"value": "Thylacinus|Archival films"},
                                    },
                                }
                            ],
                        },
                        "102": {
                            "pageid": 102,
                            "title": "File:Still_Image.jpg",
                            "imageinfo": [
                                {
                                    "url": "https://upload.wikimedia.org/Still_Image.jpg",
                                    "mime": "image/jpeg",
                                }
                            ],
                        },
                    }
                }
            },
        )
    )

    connector = WikimediaConnector(test_settings)
    items = await connector.search("Thylacinus cynocephalus")
    assert len(items) == 1
    assert items[0].source_id == "101"
    assert items[0].title == "Thylacine_1933.webm"
    assert items[0].uploader_name == "NFSA Australia"
    assert items[0].description == "Last known footage"
    assert items[0].raw_license == "Public domain"
    assert items[0].categories == ["Thylacinus", "Archival films"]
    assert items[0].duration_sec == 22.5


@respx.mock
async def test_internet_archive_connector_resolves_mp4_stream(
    test_settings: Settings,
) -> None:
    """Internet Archive connector filters movies and resolves playable .mp4 stream URL."""
    respx.get(IA_SEARCH_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "response": {
                    "docs": [
                        {
                            "identifier": "thylacine_1933_nfsa",
                            "title": "Tasmanian Tiger 1933",
                            "description": "Historic zoo footage",
                            "creator": "National Film and Sound Archive",
                            "licenseurl": "https://creativecommons.org/publicdomain/mark/1.0/",
                        }
                    ]
                }
            },
        )
    )
    respx.get("https://archive.org/metadata/thylacine_1933_nfsa").mock(
        return_value=httpx.Response(
            200,
            json={
                "files": [
                    {"name": "thylacine.ogv", "length": "42.0"},
                    {"name": "thylacine.mp4", "length": "42.0", "width": "1280", "height": "720"},
                ],
                "metadata": {"creator": "National Film and Sound Archive"},
            },
        )
    )

    connector = InternetArchiveConnector(test_settings)
    items = await connector.search("Tasmanian tiger")
    assert len(items) == 1
    assert items[0].source_id == "thylacine_1933_nfsa"
    assert (
        items[0].stream_url
        == "https://archive.org/download/thylacine_1933_nfsa/thylacine.mp4"
    )
    assert items[0].duration_sec == 42.0
    assert items[0].width == 1280


@respx.mock
async def test_youtube_cc_50_id_batching_and_7_day_cache(
    test_settings: Settings,
    db_manager: DatabaseManager,
) -> None:
    """YouTube CC uses maxResults=50, single videos.list batch, and caches for 7 days."""
    yt_settings = test_settings.model_copy(update={"youtube_api_key": "fake-yt-key"})

    search_route = respx.get(YOUTUBE_SEARCH_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {"id": {"videoId": "vidA"}},
                    {"id": {"videoId": "vidB"}},
                ]
            },
        )
    )
    videos_route = respx.get(YOUTUBE_VIDEOS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "vidA",
                        "snippet": {
                            "title": "Thylacine CC Clip",
                            "description": "CC footage",
                            "channelTitle": "ArchiveChannel",
                            "channelId": "UC123",
                            "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/vidA/hq.jpg"}},
                        },
                        "contentDetails": {"duration": "PT1M15S"},
                        "status": {"license": "creativeCommon"},
                    },
                    {
                        "id": "vidB",
                        "snippet": {
                            "title": "Standard License Clip",
                            "description": "Should be filtered out",
                            "channelTitle": "OtherChannel",
                        },
                        "contentDetails": {"duration": "PT30S"},
                        "status": {"license": "youtube"},
                    },
                ]
            },
        )
    )

    connector = YouTubeCCConnector(yt_settings, db=db_manager)

    # First call hits search.list (maxResults=50) and a single batched videos.list
    first = await connector.search("Tasmanian tiger")
    assert len(first) == 1
    assert first[0].source_id == "vidA"
    assert first[0].duration_sec == 75.0
    assert search_route.call_count == 1
    assert videos_route.call_count == 1

    # Verify maxResults=50 and videoLicense=creativeCommon on search request
    search_params = dict(search_route.calls[0].request.url.params)
    assert search_params["maxResults"] == "50"
    assert search_params["videoLicense"] == "creativeCommon"
    # Verify both IDs were batched into one videos.list call
    videos_params = dict(videos_route.calls[0].request.url.params)
    assert videos_params["id"] == "vidA,vidB"

    # Second identical call MUST hit api_query_cache without calling YouTube API again
    second = await connector.search("Tasmanian tiger")
    assert len(second) == 1
    assert second[0].source_id == "vidA"
    assert search_route.call_count == 1
    assert videos_route.call_count == 1


async def test_optional_connectors_skip_gracefully_without_api_keys(
    test_settings: Settings,
) -> None:
    """YouTube, Pexels, and Pixabay return empty lists without error when API keys are unset."""
    clean_settings = test_settings.model_copy(
        update={"youtube_api_key": "", "pexels_api_key": "", "pixabay_api_key": ""}
    )
    assert await YouTubeCCConnector(clean_settings).search("nature") == []
    assert await PexelsConnector(clean_settings).search("nature") == []
    assert await PixabayConnector(clean_settings).search("nature") == []


@respx.mock
async def test_pexels_and_pixabay_orientation_filtering(test_settings: Settings) -> None:
    """Pexels and Pixabay connectors respect vertical/landscape orientation filtering."""
    stock_settings = test_settings.model_copy(
        update={"pexels_api_key": "fake-pexels", "pixabay_api_key": "fake-pixabay"}
    )

    respx.get(PEXELS_VIDEO_SEARCH_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "videos": [
                    {
                        "id": 9001,
                        "width": 1080,
                        "height": 1920,
                        "duration": 10,
                        "url": "https://www.pexels.com/video/9001/",
                        "image": "https://images.pexels.com/9001.jpg",
                        "user": {"name": "VerticalShooter"},
                        "video_files": [
                            {
                                "file_type": "video/mp4",
                                "width": 1080,
                                "link": "https://videos.pexels.com/9001.mp4",
                            }
                        ],
                    }
                ]
            },
        )
    )
    respx.get(PIXABAY_VIDEO_SEARCH_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "id": 777,
                        "tags": "forest, wildlife",
                        "duration": 14,
                        "user": "NatureFilmer",
                        "pageURL": "https://pixabay.com/videos/id-777/",
                        "videos": {
                            "large": {
                                "url": "https://cdn.pixabay.com/777.mp4",
                                "width": 1920,
                                "height": 1080,
                                "thumbnail": "https://cdn.pixabay.com/777.jpg",
                            }
                        },
                    }
                ]
            },
        )
    )

    pexels_items = await PexelsConnector(stock_settings).search("forest", orientation="vertical")
    assert len(pexels_items) == 1
    assert pexels_items[0].width == 1080
    assert pexels_items[0].height == 1920

    # Landscape Pixabay video is kept for landscape and filtered out for vertical
    pixabay_land = await PixabayConnector(stock_settings).search("forest", orientation="landscape")
    assert len(pixabay_land) == 1
    pixabay_vert = await PixabayConnector(stock_settings).search("forest", orientation="vertical")
    assert len(pixabay_vert) == 0
