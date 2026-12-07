"""The Alexa adapter: Alexa's request JSON into calls on the ChoreTracker, and its Reply back into Alexa's JSON."""

import logging
from typing import Any

from app.alexa_models import AlexaRequest
from app.conversation import HELP, ChoreTracker, Reply

logger = logging.getLogger(__name__)

WELCOME = "Hi! " + HELP
BYE = "Bye!"
ENDING_INTENTS = {"AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NoIntent"}


async def respond(tracker: ChoreTracker, alexa_request: AlexaRequest) -> dict[str, Any]:
    session_id = alexa_request.session.session_id
    request = alexa_request.request
    if request.type == "SessionEndedRequest":
        tracker.end(session_id)
        return {"version": "1.0", "response": {}}  # Alexa accepts no speech here
    if request.type == "LaunchRequest" or request.intent is None:
        return alexa_response(Reply(WELCOME, HELP))
    if request.intent.name == "ReportIntent":
        heard = alexa_request.slot_value("kid") or alexa_request.slot_value("report") or ""
        # For the Story 1 session with the girls (LOG_LEVEL=DEBUG): what Alexa heard, and whether it knew the voice
        recognised = alexa_request.context.system.person is not None
        logger.debug(f"Alexa heard {heard!r}, recognised person: {recognised}")
        return alexa_response(await tracker.hear(session_id, heard))
    if request.intent.name == "UndoIntent":
        return alexa_response(tracker.undo(session_id))
    if request.intent.name in ENDING_INTENTS:
        tracker.end(session_id)
        return alexa_response(Reply(BYE))
    return alexa_response(Reply(HELP, HELP))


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
