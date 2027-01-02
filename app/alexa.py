"""The Alexa adapter: Alexa's request JSON into calls on the ChoreTracker, and its Reply back into Alexa's JSON."""

import json
import logging
from datetime import UTC, datetime
from string import ascii_uppercase
from typing import Any

from app.alexa_models import AlexaRequest
from app.conversation import ChoreTracker, Reply
from app.standings_screen import render
from app.store import Turn

logger = logging.getLogger(__name__)

BYE = "Bye!"
# "Zosia {report}": Alexa allows no name slot next to free text, so each girl has an intent with her name as fixed words
NAMED_REPORT_INTENTS = {f"Girl{letter}ReportIntent": f"Girl {letter}" for letter in ascii_uppercase}
ENDING_INTENTS = {"AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NoIntent"}


NO_SPEECH: dict[str, Any] = {"version": "1.0", "response": {}}


async def respond(tracker: ChoreTracker, alexa_request: AlexaRequest) -> dict[str, Any]:
    request = alexa_request.request
    if alexa_request.session is None:
        logger.warning(f"Alexa sent {request.type} outside a session: {request.error}")
        return NO_SPEECH
    session_id = alexa_request.session.session_id
    if request.type == "SessionEndedRequest":
        if request.error:  # how Alexa reports that it rejected our last response, e.g. a bad Dialog.ElicitSlot
            logger.warning(f"Alexa ended the session with an error: {request.error}")
        tracker.end(session_id)
        return NO_SPEECH  # Alexa accepts no speech here
    reply = await reply_to(tracker, alexa_request, session_id)
    if reply.reprompt is None:  # Alexa sends no SessionEndedRequest for a session the skill closes itself
        tracker.end(session_id)
        return alexa_response(reply)  # no screen: the Show drops it as the session closes
    response = alexa_response(reply)
    if alexa_request.has_screen and reply.ask_for is None:  # the screen, but never alongside a question's directive
        highlighted = tracker.conversation(session_id).last_report_ids
        response["response"]["directives"] = [render(tracker.standings(datetime.now(UTC)), highlighted)]
    return response


def turn(alexa_request: AlexaRequest, response: dict[str, Any]) -> Turn:
    request = alexa_request.request
    slots = request.intent.slots if request.intent else {}
    return Turn(
        created_at=datetime.now(UTC),
        alexa_session_id=alexa_request.session.session_id if alexa_request.session else None,
        request_type=request.type,
        intent=request.intent.name if request.intent else None,
        heard=json.dumps({name: slot.value for name, slot in slots.items() if slot.value}, ensure_ascii=False),
        ended_because=request.reason,
        reply=response["response"].get("outputSpeech", {}).get("text", ""),
    )


async def reply_to(tracker: ChoreTracker, alexa_request: AlexaRequest, session_id: str) -> Reply:
    request = alexa_request.request
    if request.type == "LaunchRequest" or request.intent is None or request.intent.name == "StandingsIntent":
        return tracker.standings_reply(session_id, datetime.now(UTC))
    name = tracker.kids.name_of(NAMED_REPORT_INTENTS.get(request.intent.name, ""))
    if request.intent.name == "ReportIntent" or name:
        heard = alexa_request.slot_value("kid") or alexa_request.slot_value("report") or ""
        if name:
            heard = f"{name} {heard}".strip()
        # For the Story 1 session with the girls (LOG_LEVEL=DEBUG): what Alexa heard, and whether it knew the voice
        recognised = alexa_request.context.system.person is not None
        logger.debug(f"Alexa heard {heard!r}, recognised person: {recognised}")
        return await tracker.hear(session_id, heard)
    if request.intent.name == "UndoIntent":
        return tracker.undo(session_id)
    if request.intent.name in ENDING_INTENTS:
        return Reply(BYE)
    return tracker.help(session_id)


def alexa_response(reply: Reply) -> dict[str, Any]:
    response: dict[str, Any] = {"outputSpeech": plain_text(reply.speech), "shouldEndSession": reply.reprompt is None}
    if reply.reprompt is not None:
        response["reprompt"] = {"outputSpeech": plain_text(reply.reprompt)}
    if reply.ask_for is not None:
        response["directives"] = [elicit_slot(reply.ask_for)]
    return {"version": "1.0", "response": response}


def plain_text(text: str) -> dict[str, str]:
    return {"type": "PlainText", "text": text}


def elicit_slot(slot_name: str) -> dict[str, Any]:
    empty_slots = {name: {"name": name, "confirmationStatus": "NONE"} for name in ("report", "kid")}
    return {
        "type": "Dialog.ElicitSlot",
        "slotToElicit": slot_name,
        "updatedIntent": {"name": "ReportIntent", "confirmationStatus": "NONE", "slots": empty_slots},
    }
