"""Unusual entries to Home Assistant's webhook, sent after Alexa has been answered (plan: Parents' side)."""

import logging
from datetime import datetime
from typing import Any

import httpx

from app.standings import TIMEZONE
from app.store import Entry

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 3


def for_parent(entry_id: int, entry: Entry, chore_name: str) -> dict[str, Any]:
    """The webhook's format (plan: Parents' side); the sentence she said stays in SQLite."""
    return {
        "id": entry_id,
        "kid": entry.kid,
        "chore": chore_name,
        "level": entry.level,
        "points": entry.points,
        "detail": entry.detail,
        "status": entry.status,
        "at": datetime.fromisoformat(entry.created_at).astimezone(TIMEZONE).isoformat(),
    }


class ParentWebhook:
    """Reports queue their unusual entries; the /alexa route sends them once its answer has gone out."""

    def __init__(self, url: str | None, client: httpx.AsyncClient):
        self.url = url or ""  # empty until Home Assistant's side exists: nothing is queued
        if not self.url:
            logger.info("HA_WEBHOOK_URL is not set: unusual entries are not sent to Home Assistant")
        self.client = client
        self.waiting: list[dict[str, Any]] = []

    def queue(self, entry: dict[str, Any]) -> None:
        if self.url:
            self.waiting.append(entry)

    async def send(self) -> None:
        """Fire-and-forget: a failure is logged and that push is lost; the entry is in SQLite and the evening push."""
        waiting, self.waiting = self.waiting, []
        for entry in waiting:
            try:
                response = await self.client.post(self.url, json=entry, timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                logger.warning(f"Home Assistant's webhook failed for entry {entry['id']}: {type(e).__name__}")
