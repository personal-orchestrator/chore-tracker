"""A girl's conversation with the chore tracker, independent of Alexa: /alexa is a thin adapter over it.

State lives here, by conversation id: the follow-up question waiting for an answer, the girl named earlier in the
conversation, and the entries of the last report (for "that's wrong").
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from app.catalogue import Catalogue, Chore
from app.extraction import SELF, Extraction, ExtractionError, Extractor
from app.kids import Kids
from app.store import Entry, EntryStore

logger = logging.getLogger(__name__)

ANYTHING_ELSE = "Anything else? Or say 'that's wrong'."
WHO_DID_THAT = "Who did that?"
HELP = "Tell me what you did, for example: I unloaded the dishwasher."
NOT_UNDERSTOOD = "Sorry, I didn't catch a chore in that. " + HELP
NAME_NOT_CAUGHT = "Sorry, I didn't catch the name. Ask a parent to add it."
TRY_AGAIN = "Sorry, I couldn't work that out just now. Please try again in a minute."
TAKEN_BACK = "OK, I've taken that back. " + ANYTHING_ELSE
NOTHING_TO_TAKE_BACK = "There's nothing to take back. " + ANYTHING_ELSE
MAX_NAME_MISSES = 2


@dataclass
class Reply:
    speech: str
    reprompt: str | None = None  # None ends the session
    ask_for: Literal["kid", "report"] | None = None  # the slot the answer is expected in


@dataclass
class ReportedChore:
    kids: list[str]
    chore: Chore | None  # None: something she did only for herself
    detail: str
    level: int | None  # 1-based; None when the report did not say enough, or the chore has no levels
    unknown_name: bool = False  # it names a girl kids.yaml does not know (yet): ask, never assume

    @property
    def needs_name(self) -> bool:
        return self.unknown_name or not self.kids


@dataclass
class PendingReport:
    said: str
    chores: list[ReportedChore]
    extraction_json: str
    follow_up: str | None = None  # the detail question, once asked; asked at most once
    name_misses: int = 0

    @property
    def waiting_for_name(self) -> bool:
        return any(chore.needs_name for chore in self.chores)


@dataclass
class Conversation:
    id: str
    kid: str | None = None
    last_report_ids: list[int] = field(default_factory=list)
    pending: PendingReport | None = None


def unique(names: list[str]) -> list[str]:
    return list(dict.fromkeys(names))


def points_text(points: float) -> str:
    return f"{points:g} point{'' if points == 1 else 's'}"


class ChoreTracker:
    def __init__(self, catalogue: Catalogue, kids: Kids, extractor: Extractor, store: EntryStore):
        self.catalogue = catalogue
        self.kids = kids
        self.extractor = extractor
        self.store = store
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
            if pending.waiting_for_name:
                return self.name_answer(conversation, pending, text)
            return await self.detail_answer(conversation, pending, text)
        except ExtractionError:
            conversation.pending = None
            return Reply(TRY_AGAIN)

    def help(self, conversation_id: str) -> Reply:
        """Anything else she says drops a waiting question, so her next report is not taken as its answer."""
        self.conversation(conversation_id).pending = None
        return Reply(HELP, HELP)

    def undo(self, conversation_id: str) -> Reply:
        conversation = self.conversation(conversation_id)
        if conversation.pending is not None:
            conversation.pending = None
            return Reply(TAKEN_BACK, ANYTHING_ELSE)
        if not conversation.last_report_ids:
            return Reply(NOTHING_TO_TAKE_BACK, ANYTHING_ELSE)
        self.store.mark_undone(conversation.last_report_ids)
        logger.info(f"Entries {conversation.last_report_ids} undone")
        conversation.last_report_ids = []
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
            for chore in pending.chores:
                if chore.needs_name:
                    chore.kids = unique([*chore.kids, kid])
                    chore.unknown_name = False
            return self.next_step(conversation, pending)
        pending.name_misses += 1
        logger.info(f"Name not recognised, heard {text!r}: add this spelling to kids.yaml and the KID_NAME slot")
        if pending.name_misses < MAX_NAME_MISSES:
            return Reply(WHO_DID_THAT, WHO_DID_THAT, ask_for="kid")
        conversation.pending = None
        return Reply(NAME_NOT_CAUGHT)

    async def detail_answer(self, conversation: Conversation, pending: PendingReport, text: str) -> Reply:
        """Scores the answer with a second call; it only settles the level, and detail, of the chores asked about."""
        pending.said = f'{pending.said}\nAsked "{pending.follow_up}", she answered: {text}'
        extraction = await self.extractor.extract(self.kids.anonymise(pending.said))
        rescored = {chore.chore.id: chore for chore in self.reported_chores(extraction) if chore.chore}
        for chore in pending.chores:
            if chore.chore and chore.level is None and chore.chore.id in rescored:
                chore.level = rescored[chore.chore.id].level
                chore.detail = rescored[chore.chore.id].detail or chore.detail
        pending.extraction_json = extraction.model_dump_json()
        return self.next_step(conversation, pending)  # a level still unclear is stored as level 1

    def next_step(self, conversation: Conversation, pending: PendingReport) -> Reply:
        """Asks for the name first, then for the detail of a meal or a cleanup, then stores the report."""
        for chore in pending.chores:
            if not chore.kids and not chore.unknown_name and conversation.kid:
                chore.kids = [conversation.kid]
        if pending.waiting_for_name:
            return Reply(WHO_DID_THAT, WHO_DID_THAT, ask_for="kid")
        follow_up = next(
            (c.chore.follow_up for c in pending.chores if c.chore and c.chore.follow_up and c.level is None), None
        )
        if follow_up and pending.follow_up is None:
            pending.follow_up = follow_up
            return Reply(follow_up, follow_up, ask_for="report")
        return self.store_report(conversation, pending)

    def store_report(self, conversation: Conversation, pending: PendingReport) -> Reply:
        conversation.pending = None
        entries = [self.entry(conversation, pending, chore, kid) for chore in pending.chores for kid in chore.kids]
        conversation.last_report_ids = self.store.add(entries)
        logger.info(f"Entries {conversation.last_report_ids} stored")
        kids = {entry.kid for entry in entries}
        conversation.kid = kids.pop() if len(kids) == 1 else None
        return Reply(f"Got it. {' '.join(map(self.confirmation, entries))} {ANYTHING_ELSE}", ANYTHING_ELSE)

    def reported_chores(self, extraction: Extraction) -> list[ReportedChore]:
        """The level rules: whatever the model returns, the chore is one we know and the level one it has."""
        reported = []
        for extracted in extraction.entries:
            kids = unique([name for placeholder in extracted.kids if (name := self.kids.name_of(placeholder))])
            unknown = [said for said in extracted.kids if self.kids.name_of(said) is None]
            if unknown:
                logger.info(f"Names not in kids.yaml: {unknown}: add the spellings Alexa produces")
            chore = None if extracted.chore == SELF else self.catalogue.chore_or_other(extracted.chore)
            level = extracted.level if chore and chore.levels else None
            if level is not None and chore is not None:
                level = min(max(level, 1), len(chore.levels))
            reported.append(ReportedChore(kids, chore, extracted.detail, level, unknown_name=bool(unknown)))
        return reported

    def entry(self, conversation: Conversation, pending: PendingReport, reported: ReportedChore, kid: str) -> Entry:
        chore = reported.chore
        level = chore.levels[(reported.level or 1) - 1] if chore and chore.levels else None  # unclear: level 1
        points = level.points if level else chore.points if chore else 0
        return Entry(
            created_at=datetime.now(UTC).isoformat(),
            kid=kid,
            chore=chore.id if chore else SELF,
            detail=reported.detail,
            level=level.name if level else None,
            points=round(points / len(reported.kids), 1),  # a chore done together is split: points mean effort
            said_text=pending.said,
            extraction_json=pending.extraction_json,
            status="ok" if chore else "self",
            alexa_session_id=conversation.id,
        )

    def confirmation(self, entry: Entry) -> str:
        if entry.status == "self":
            return f"{entry.kid}: that's for you, so it doesn't score."
        parts = [self.catalogue.chore_or_other(entry.chore).name, entry.detail, entry.level, points_text(entry.points)]
        return f"{entry.kid}: {', '.join(part for part in parts if part)}."
