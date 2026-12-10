"""Unusual entries to Home Assistant's webhook, sent after Alexa has been answered (plan: Parents' side)."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 3


class ParentWebhook:
    """Reports queue their unusual entries; the /alexa route sends them once its answer has gone out."""

    def __init__(self, url: str | None, client: httpx.AsyncClient):
        self.url = url  # None until Home Assistant's side exists: nothing is queued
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
                response = await self.client.post(self.url or "", json=entry, timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
            except httpx.HTTPError as e:
                logger.warning(f"Home Assistant's webhook failed for entry {entry['id']}: {type(e).__name__}")
