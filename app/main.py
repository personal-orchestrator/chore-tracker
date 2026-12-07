import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from app.alexa_models import AlexaRequest
from app.alexa_verification import AlexaVerificationError, check_signature, check_skill_id, check_timestamp
from app.config import settings

logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI()


async def verified_alexa_request(request: Request) -> AlexaRequest:
    body = await request.body()
    now = datetime.now(UTC)
    try:
        alexa_request = AlexaRequest.model_validate_json(body)
        check_skill_id(alexa_request.context.system.application.application_id, settings.alexa_skill_id)
        check_timestamp(alexa_request.request.timestamp, now)
        await run_in_threadpool(  # fetches the certificate chain on a cache miss
            check_signature,
            body,
            request.headers.get("Signature-256", ""),
            request.headers.get("SignatureCertChainUrl", ""),
            now,
        )
    except (ValidationError, AlexaVerificationError) as e:
        logger.warning(f"Rejected an /alexa request: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request verification failed")
    return alexa_request


@app.post("/alexa")
def alexa(alexa_request: Annotated[AlexaRequest, Depends(verified_alexa_request)]) -> dict[str, Any]:
    # Story 1 spike: log what Alexa heard, and whether it recognised the speaker, then echo it back
    heard = alexa_request.slot_value("report") or alexa_request.slot_value("kid")
    person = alexa_request.context.system.person
    logger.info(
        f"Alexa {alexa_request.request.type} "
        f"{alexa_request.request.intent.name if alexa_request.request.intent else ''}: "
        f"heard {heard!r}, recognised person: {person is not None}"
    )
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "PlainText", "text": f"I heard: {heard}" if heard else "I didn't hear a report."},
            "shouldEndSession": False,
        },
    }
