"""A girl's conversation with the chore tracker, independent of Alexa: /alexa is a thin adapter over it.

State lives here, by conversation id: the report waiting for an answer, who is speaking once that is known, and the
entries of the last report (for "that's wrong").
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from app.catalogue import OTHER, Catalogue, Chore
from app.extraction import SELF, Extraction, ExtractionError, Extractor
from app.kids import Kids
from app.parent_webhook import ParentWebhook
from app.standings import TIMEZONE, Standings, compute
from app.standings_speech import standings_speech
from app.store import Entry, EntryStore

logger = logging.getLogger(__name__)

ANYTHING_ELSE = "Anything else? Or say 'that's wrong'."
WHATS_YOUR_NAME = "What's your name?"
NAME_AGAIN = "Sorry, I didn't catch your name. " + WHATS_YOUR_NAME
HELP = "Tell me what you did, for example: I unloaded the dishwasher."
NOT_UNDERSTOOD = "Sorry, I didn't catch a chore in that. " + HELP
NAME_NOT_CAUGHT = "Sorry, I didn't catch the name. Ask a parent to add it."
SAY_THE_NAMES = "Sorry, I didn't catch who did that. Please tell me again, with the names."
TRY_AGAIN = "Sorry, I couldn't work that out just now. Please try again in a minute."
TAKEN_BACK = "OK, I've taken that back. " + ANYTHING_ELSE
NOTHING_TO_TAKE_BACK = "There's nothing to take back. " + ANYTHING_ELSE
WHAT_DID_YOU_DO = "Tell me what you did, or say stop."
MAX_NAME_MISSES = 2
FLAG_ABOVE_POINTS = 5  # an entry worth more is pushed to the parent at once (plan: Parents' side)


@dataclass
class Reply:
    speech: str
    reprompt: str | None = None  # None ends the session
    ask_for: Literal["kid", "report"] | None = None  # the slot the answer is expected in


@dataclass
class ReportedChore:
    kids: list[str]
    speaker: bool  # the girl talking did it too
    chore: Chore | None  # None: something she did only for herself
    detail: str
    level: int | None  # 1-based; None when the report did not say enough, or the chore has no levels
    unknown_names: list[str]  # who else did it, unrecognised: the report is dropped, never guessed


@dataclass
class PendingReport:
    said: str
    chores: list[ReportedChore]
    extraction_json: str
    follow_up: str | None = None  # the detail question asked last
    asked: set[str] = field(default_factory=set)  # each detail question is asked once
    name_misses: int = 0


@dataclass
class Conversation:
    id: str
    kid: str | None = None  # who is speaking: only ever from her answer to "What's your name?"
    last_report_ids: list[int] = field(default_factory=list)
    last_report_flagged: list[dict[str, Any]] = field(default_factory=list)  # as sent to Home Assistant
    pending: PendingReport | None = None

    @property
    def waiting_for_name(self) -> bool:
        return self.kid is None and self.pending is not None and any(c.speaker for c in self.pending.chores)


def unique(names: list[str]) -> list[str]:
    return list(dict.fromkeys(names))


def unusual(chore: Chore | None, points: float) -> bool:
    """For the parent to see at once (plan: Parents' side); a chore for herself (None) is not."""
    return chore is not None and (chore.id == OTHER or points > FLAG_ABOVE_POINTS)


def points_text(points: float) -> str:
    return f"{points:g} point{'' if points == 1 else 's'}"


class ChoreTracker:
    def __init__(
        self, catalogue: Catalogue, kids: Kids, extractor: Extractor, store: EntryStore, webhook: ParentWebhook
    ):
        self.catalogue = catalogue
        self.kids = kids
        self.extractor = extractor
        self.store = store
        self.webhook = webhook
        self.conversations: dict[str, Conversation] = {}

    def conversation(self, conversation_id: str) -> Conversation:
        return self.conversations.setdefault(conversation_id, Conversation(conversation_id))

    def end(self, conversation_id: str) -> None:
        self.conversations.pop(conversation_id, None)

    async def hear(self, conversation_id: str, text: str) -> Reply:
        conversation = self.conversation(conversation_id)
        pending = conversation.pending
        try:
            if pending is None:
                return await self.new_report(conversation, text)
            if conversation.waiting_for_name:
                return self.name_answer(conversation, pending, text)
            return await self.detail_answer(conversation, pending, text)
        except ExtractionError:
            conversation.pending = None
            return Reply(TRY_AGAIN)

    def help(self, conversation_id: str) -> Reply:
        """Anything else she says drops a waiting question, so her next report is not taken as its answer."""
        self.conversation(conversation_id).pending = None
        return Reply(HELP, HELP)

    def standings(self, now: datetime) -> Standings:
        return compute(self.store.counted(), self.kids, self.catalogue, now)

    def standings_reply(self, conversation_id: str, now: datetime) -> Reply:
        """The session stays open, so she can report next and the Show keeps the screen up."""
        self.conversation(conversation_id).pending = None  # as in help(): a waiting question is dropped
        speech = standings_speech(self.standings(now), now)
        return Reply(f"{speech} {WHAT_DID_YOU_DO}", WHAT_DID_YOU_DO)

    def undo(self, conversation_id: str) -> Reply:
        conversation = self.conversation(conversation_id)
        if conversation.pending is not None:
            conversation.pending = None
            return Reply(TAKEN_BACK, ANYTHING_ELSE)
        if not conversation.last_report_ids:
            return Reply(NOTHING_TO_TAKE_BACK, ANYTHING_ELSE)
        self.store.mark_undone(conversation.last_report_ids)
        logger.info(f"Entries {conversation.last_report_ids} undone")
        for flagged in conversation.last_report_flagged:  # so the parent's push for it is cleared
            self.webhook.queue({**flagged, "status": "undone"})
        conversation.last_report_ids, conversation.last_report_flagged = [], []
        conversation.kid = None  # the name may be what was wrong
        return Reply(TAKEN_BACK, ANYTHING_ELSE)

    async def new_report(self, conversation: Conversation, text: str) -> Reply:
        if not text.strip():
            return Reply(HELP, HELP)
        extraction = await self.extractor.extract(self.kids.anonymise(text))
        if not extraction.entries:
            return Reply(NOT_UNDERSTOOD, HELP)
        conversation.pending = PendingReport(text, self.reported_chores(extraction), extraction.model_dump_json())
        return self.next_step(conversation, conversation.pending)

    def name_answer(self, conversation: Conversation, pending: PendingReport, text: str) -> Reply:
        kid = self.kids.find(text)
        if kid is not None:
            conversation.kid = kid
            return self.next_step(conversation, pending)
        pending.name_misses += 1
        logger.info(f"Name not recognised, heard {text!r}: add this spelling to kids.yaml and the KID_NAME slot")
        if pending.name_misses < MAX_NAME_MISSES:
            return Reply(NAME_AGAIN, WHATS_YOUR_NAME, ask_for="kid")
        conversation.pending = None
        return Reply(NAME_NOT_CAUGHT)

    async def detail_answer(self, conversation: Conversation, pending: PendingReport, text: str) -> Reply:
        """Once every detail question is answered, a second call reads the report again with all the answers."""
        pending.said = f'{pending.said}\nAsked "{pending.follow_up}", the answer was: {text}'
        if self.unasked_follow_up(pending) is None:
            extraction = await self.extractor.extract(self.kids.anonymise(pending.said))
            if extraction.entries:  # if the model finds nothing in the longer text, keep the first reading
                pending.chores = self.reported_chores(extraction)
                pending.extraction_json = extraction.model_dump_json()
        return self.next_step(conversation, pending)

    def next_step(self, conversation: Conversation, pending: PendingReport) -> Reply:
        """Drops a report naming someone unrecognised; else asks the speaker's name if needed, then each detail."""
        if any(chore.unknown_names for chore in pending.chores):
            conversation.pending = None
            return Reply(SAY_THE_NAMES, HELP)
        if conversation.waiting_for_name:
            return Reply(WHATS_YOUR_NAME, WHATS_YOUR_NAME, ask_for="kid")
        follow_up = self.unasked_follow_up(pending)
        if follow_up:
            pending.follow_up = follow_up
            pending.asked.add(follow_up)
            return Reply(follow_up, follow_up, ask_for="report")
        return self.store_report(conversation, pending)  # a level still unclear is stored as level 1

    @staticmethod
    def unasked_follow_up(pending: PendingReport) -> str | None:
        unasked = (
            c.chore.follow_up
            for c in pending.chores
            if c.chore and c.chore.follow_up and c.level is None and c.chore.follow_up not in pending.asked
        )
        return next(unasked, None)

    def store_report(self, conversation: Conversation, pending: PendingReport) -> Reply:
        conversation.pending = None
        for chore in pending.chores:
            if chore.speaker and conversation.kid:
                chore.kids = unique([*chore.kids, conversation.kid])
        entries = [self.entry(conversation, pending, chore, kid) for chore in pending.chores for kid in chore.kids]
        conversation.last_report_ids = self.store.add(entries)
        logger.info(f"Entries {conversation.last_report_ids} stored")
        conversation.last_report_flagged = [
            self.for_parent(entry_id, entry)
            for entry_id, entry in zip(conversation.last_report_ids, entries)
            if entry.flagged
        ]
        for flagged in conversation.last_report_flagged:
            self.webhook.queue(flagged)
        return Reply(f"Got it. {' '.join(map(self.confirmation, entries))} {ANYTHING_ELSE}", ANYTHING_ELSE)

    def reported_chores(self, extraction: Extraction) -> list[ReportedChore]:
        """The level rules: whatever the model returns, the chore is one we know and the level one it has."""
        reported = []
        for extracted in extraction.entries:
            kids = unique([name for placeholder in extracted.kids if (name := self.kids.name_of(placeholder))])
            # A misheard name the model put in kids is as unknown as one in unknown_names
            unknown = [said for said in extracted.kids if self.kids.name_of(said) is None] + extracted.unknown_names
            if unknown:
                logger.info(f"Not recognised as one of the girls: {unknown}; a new spelling goes in kids.yaml")
            chore = None if extracted.chore == SELF else self.catalogue.chore_or_other(extracted.chore)
            level = extracted.level if chore and chore.levels else None
            if level is not None and chore is not None:
                level = min(max(level, 1), len(chore.levels))
            detail = self.kids.restore_names(extracted.detail)
            speaker = extracted.speaker or not (kids or unknown)
            reported.append(ReportedChore(kids, speaker, chore, detail, level, unknown))
        return reported

    def entry(self, conversation: Conversation, pending: PendingReport, reported: ReportedChore, kid: str) -> Entry:
        chore = reported.chore
        level = chore.levels[(reported.level or 1) - 1] if chore and chore.levels else None  # unclear: level 1
        full = level.points if level else chore.points if chore else 0
        points = round(full / len(reported.kids), 1)  # a chore done together is split: points mean effort
        return Entry(
            created_at=datetime.now(UTC),
            kid=kid,
            chore=chore.id if chore else SELF,
            detail=reported.detail,
            level=level.name if level else None,
            points=points,
            said_text=pending.said,
            extraction_json=pending.extraction_json,
            status="ok" if chore else "self",
            flagged=unusual(chore, points),
            alexa_session_id=conversation.id,
        )

    def for_parent(self, entry_id: int, entry: Entry) -> dict[str, Any]:
        """The webhook's format (plan: Parents' side); the sentence she said stays in SQLite."""
        return {
            "id": entry_id,
            "kid": entry.kid,
            "chore": self.catalogue.chore_or_other(entry.chore).name,
            "level": entry.level,
            "points": entry.points,
            "detail": entry.detail,
            "status": entry.status,
            "at": entry.created_at.astimezone(TIMEZONE).isoformat(),
        }

    def confirmation(self, entry: Entry) -> str:
        if entry.status == "self":
            return f"{entry.kid}: that's for you, so it doesn't score."
        parts = [self.catalogue.chore_or_other(entry.chore).name, entry.detail, entry.level, points_text(entry.points)]
        return f"{entry.kid}: {', '.join(part for part in parts if part)}."
