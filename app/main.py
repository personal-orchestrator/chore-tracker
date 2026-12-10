import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langchain_groq import ChatGroq
from pydantic import ValidationError

from app.alexa import respond, turn
from app.alexa_models import AlexaRequest
from app.alexa_verification import AlexaVerificationError, check_signature, check_skill_id, check_timestamp
from app.catalogue import load_catalogue
from app.config import settings
from app.conversation import ChoreTracker
from app.extraction import Extractor
from app.kids import load_kids
from app.parent_webhook import ParentWebhook
from app.standings_speech import SpokenStandings, with_sentences
from app.store import EntryStore

logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def build_tracker(client: httpx.AsyncClient) -> ChoreTracker:
    catalogue = load_catalogue(settings.catalogue_path)
    kids = load_kids(settings.kids_path)
    llm = ChatGroq(
        api_key=settings.groq_api_key,
        model_name=settings.groq_model,
        temperature=0,
        reasoning_effort="low",  # gpt-oss reasons before answering; low keeps it inside Alexa's 8 seconds
        max_retries=0,
    )
    store = EntryStore(settings.data_dir / "chores.db")
    webhook_url = settings.ha_webhook_url.get_secret_value() if settings.ha_webhook_url else None
    return ChoreTracker(
        catalogue, kids, Extractor(llm, catalogue, kids.placeholders), store, ParentWebhook(webhook_url, client)
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with httpx.AsyncClient() as client:
        app.state.tracker = build_tracker(client)  # at startup: a missing kids.yaml or catalogue stops the pod at once
        yield


app = FastAPI(lifespan=lifespan)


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


def get_tracker(request: Request) -> ChoreTracker:
    return request.app.state.tracker


@app.post("/alexa")
async def alexa(
    alexa_request: Annotated[AlexaRequest, Depends(verified_alexa_request)],
    tracker: Annotated[ChoreTracker, Depends(get_tracker)],
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    background_tasks.add_task(tracker.webhook.send)  # after the answer: Alexa waits for nothing but the speech
    response = await respond(tracker, alexa_request)
    tracker.store.add_turn(turn(alexa_request, response))
    return response


def bearer_token(credentials: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]) -> None:
    if not secrets.compare_digest(credentials.credentials, settings.api_token.get_secret_value()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong token")


@app.get("/standings", dependencies=[Depends(bearer_token)])
def get_standings(tracker: Annotated[ChoreTracker, Depends(get_tracker)]) -> SpokenStandings:
    return with_sentences(tracker.standings(datetime.now(UTC)))


@app.post("/entries/{entry_id}/reject", dependencies=[Depends(bearer_token)], status_code=status.HTTP_204_NO_CONTENT)
def reject(entry_id: int, tracker: Annotated[ChoreTracker, Depends(get_tracker)]) -> Response:
    if not tracker.store.reject(entry_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No entry that counts has this id")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
