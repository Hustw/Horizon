import asyncio
from datetime import datetime, timedelta, timezone

import httpx

from src.models import AttentionVCConfig, SourceType
from src.scrapers.attentionvc import AttentionVCScraper


def _config(limit: int = 20, **overrides) -> AttentionVCConfig:
    values = dict(
        enabled=True,
        window="3d",
        category="ai",
        lang="en",
        limit=limit,
    )
    values.update(overrides)
    return AttentionVCConfig(**values)


def _entry(**overrides) -> dict:
    entry = {
        "rank": 1,
        "tweetId": "1234567890",
        "title": "A useful AI agents thread",
        "tweetCreatedAt": "2030-01-01T12:00:00Z",
        "author": {
            "handle": "builder",
            "name": "AI Builder",
            "followers": 42000,
            "accountBasedIn": "US",
            "isBlueVerified": True,
        },
        "viewCount": 100000,
        "likeCount": 2500,
        "retweetCount": 320,
        "replyCount": 75,
        "previewText": "A useful AI agents thread with implementation details.",
        "coverImageUrl": "https://example.com/cover.png",
        "category": "ai",
        "subcategory": "agents",
        "tags": ["agent", "llm"],
        "lang": "en",
        "langsDetected": ["en"],
    }
    entry.update(overrides)
    return entry


def test_attentionvc_fetch_maps_content_item():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": [_entry()]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert len(items) == 1
    item = items[0]
    assert item.id == "attentionvc:tweet:1234567890"
    assert item.source_type == SourceType.ATTENTIONVC
    assert str(item.url) == "https://x.com/builder/status/1234567890"
    assert item.author == "@builder"
    assert item.metadata["favorite_count"] == 2500
    assert item.metadata["retweet_count"] == 320
    assert item.metadata["reply_count"] == 75
    assert item.metadata["views"] == 100000
    assert item.metadata["source_name"] == "AttentionVC"
    assert requests[0].url.params["window"] == "3d"
    assert requests[0].url.params["category"] == "ai"
    assert requests[0].url.params["lang"] == "en"


def test_attentionvc_filters_non_english_and_invalid_rows():
    payload = {
        "data": [
            _entry(tweetId="valid", title="", previewText="Fallback title from text"),
            _entry(tweetId="fr", lang="fr", langsDetected=["fr"]),
            _entry(tweetId="", title="missing tweet id"),
            _entry(tweetId="missing_handle", author={}),
            _entry(tweetId="old", tweetCreatedAt="2020-01-01T12:00:00Z"),
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert len(items) == 1
    assert items[0].id == "attentionvc:tweet:valid"
    assert items[0].title == "Fallback title from text"


def test_attentionvc_respects_time_window_by_default():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [_entry(tweetId="old", tweetCreatedAt="2020-01-01T12:00:00Z")]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert items == []


def test_attentionvc_can_ignore_global_time_window():
    published = datetime.now(timezone.utc) - timedelta(hours=48)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [_entry(tweetId="older_than_global", tweetCreatedAt=published.isoformat())]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(respect_time_window=False), client)

    items = asyncio.run(scraper.fetch(datetime.now(timezone.utc) - timedelta(hours=24)))
    asyncio.run(client.aclose())

    assert len(items) == 1
    assert items[0].id == "attentionvc:tweet:older_than_global"


def test_attentionvc_filters_rows_older_than_source_window():
    published = datetime.now(timezone.utc) - timedelta(days=10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [_entry(tweetId="stale", tweetCreatedAt=published.isoformat())]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(respect_time_window=False), client)

    items = asyncio.run(scraper.fetch(datetime.now(timezone.utc) - timedelta(hours=24)))
    asyncio.run(client.aclose())

    assert items == []


def test_attentionvc_allows_zxx_without_detected_langs():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"items": [_entry(tweetId="zxx", lang="zxx", langsDetected=[])]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert len(items) == 1
    assert items[0].id == "attentionvc:tweet:zxx"


def test_attentionvc_extracts_top_level_entries_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"entries": [_entry(tweetId="entry")]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert len(items) == 1
    assert items[0].id == "attentionvc:tweet:entry"


def test_attentionvc_failure_returns_empty_list():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = AttentionVCScraper(_config(), client)

    items = asyncio.run(scraper.fetch(datetime(2029, 12, 31, tzinfo=timezone.utc)))
    asyncio.run(client.aclose())

    assert items == []
