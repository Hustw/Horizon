"""AttentionVC public leaderboard scraper for viral AI X posts."""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from dateutil.parser import isoparse
import httpx

from ..models import AttentionVCConfig, ContentItem, SourceType
from .base import BaseScraper

logger = logging.getLogger(__name__)


class AttentionVCScraper(BaseScraper):
    """Fetch viral AI-related X posts from AttentionVC's public API."""

    BASE_URL = "https://reply-vc-90459984647.us-central1.run.app/v1/articles/leaderboard"

    def __init__(self, config: AttentionVCConfig, http_client: httpx.AsyncClient):
        """Initialize scraper."""
        super().__init__(config, http_client)
        self.cfg = config

    async def fetch(self, since: datetime) -> List[ContentItem]:
        """Fetch leaderboard entries and convert them to ContentItems."""
        if not self.cfg.enabled:
            return []

        rows = await self._fetch_rows()
        items: List[ContentItem] = []
        source_cutoff = self._window_cutoff()
        for row in rows:
            item = self._row_to_item(row)
            if item is None:
                continue
            if source_cutoff and item.published_at < source_cutoff:
                continue
            if self.cfg.respect_time_window and item.published_at < since:
                continue
            if not self._is_english(row):
                continue
            items.append(item)

        return items[: self.cfg.limit]

    async def _fetch_rows(self) -> List[dict]:
        """Call AttentionVC and return leaderboard rows."""
        params = {
            "window": self.cfg.window,
            "category": self.cfg.category,
            "lang": self.cfg.lang,
            "limit": max(30, self.cfg.limit),
        }
        try:
            response = await self.client.get(
                self.BASE_URL,
                params=params,
                headers={"Accept": "application/json", "User-Agent": "Horizon/1.0"},
                timeout=20.0,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            logger.warning("AttentionVC fetch failed: %s", exc)
            return []

        return self._extract_rows(payload)

    @staticmethod
    def _extract_rows(payload) -> List[dict]:
        """Handle common list/object response shapes from the public API."""
        if isinstance(payload, list):
            return [row for row in payload if isinstance(row, dict)]
        if not isinstance(payload, dict):
            return []

        candidates = [
            payload.get("entries"),
            payload.get("data"),
            payload.get("articles"),
            payload.get("items"),
            payload.get("rows"),
        ]
        for candidate in candidates:
            if isinstance(candidate, list):
                return [row for row in candidate if isinstance(row, dict)]
            if isinstance(candidate, dict):
                rows = (
                    candidate.get("entries")
                    or candidate.get("rows")
                    or candidate.get("items")
                    or candidate.get("articles")
                )
                if isinstance(rows, list):
                    return [row for row in rows if isinstance(row, dict)]
        return []

    def _row_to_item(self, row: dict) -> Optional[ContentItem]:
        """Convert one AttentionVC row into a ContentItem."""
        tweet_id = str(row.get("tweetId") or row.get("tweet_id") or "").strip()
        author = row.get("author") or {}
        handle = str(
            author.get("handle")
            or row.get("handle")
            or row.get("username")
            or ""
        ).strip().lstrip("@")
        if not tweet_id or not handle:
            return None

        published_at = self._parse_datetime(row.get("tweetCreatedAt") or row.get("createdAt"))
        if published_at is None:
            return None

        preview_text = (row.get("previewText") or row.get("text") or "").strip()
        title = (row.get("title") or "").strip()
        if not title and preview_text:
            title = self._truncate(preview_text, 140)
        if not title:
            return None

        view_count = self._int(row.get("viewCount"))
        like_count = self._int(row.get("likeCount"))
        retweet_count = self._int(row.get("retweetCount"))
        reply_count = self._int(row.get("replyCount"))
        langs_detected = row.get("langsDetected") or []

        return ContentItem(
            id=self._generate_id(SourceType.ATTENTIONVC.value, "tweet", tweet_id),
            source_type=SourceType.ATTENTIONVC,
            title=title,
            url=f"https://x.com/{handle}/status/{tweet_id}",
            content=preview_text or title,
            author=f"@{handle}",
            published_at=published_at,
            metadata={
                "rank": self._int(row.get("rank")),
                "tweet_id": tweet_id,
                "handle": handle,
                "author_name": author.get("name"),
                "followers": self._int(author.get("followers")),
                "views": view_count,
                "view_count": view_count,
                "favorite_count": like_count,
                "retweet_count": retweet_count,
                "reply_count": reply_count,
                "cover_image_url": row.get("coverImageUrl"),
                "category": row.get("category"),
                "subcategory": row.get("subcategory"),
                "tags": row.get("tags") or [],
                "lang": row.get("lang"),
                "langs_detected": langs_detected,
                "source_name": "AttentionVC",
            },
        )

    @staticmethod
    def _is_english(row: dict) -> bool:
        """Return whether AttentionVC detected an English/no-language entry."""
        langs = row.get("langsDetected") or []
        if langs:
            return "en" in langs
        return row.get("lang") in ("en", "zxx")

    @staticmethod
    def _parse_datetime(value) -> Optional[datetime]:
        if not value:
            return None
        try:
            dt = isoparse(str(value))
        except (TypeError, ValueError):
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _window_cutoff(self) -> Optional[datetime]:
        """Best-effort local cutoff for stale AttentionVC cache rows."""
        match = re.fullmatch(r"(\d+)([hd])", self.cfg.window.strip().lower())
        if not match:
            return None
        amount = int(match.group(1))
        unit = match.group(2)
        delta = timedelta(hours=amount) if unit == "h" else timedelta(days=amount)
        return datetime.now(timezone.utc) - delta

    @staticmethod
    def _int(value) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _truncate(value: str, limit: int) -> str:
        if len(value) <= limit:
            return value
        return value[: limit - 1].rstrip() + "..."
