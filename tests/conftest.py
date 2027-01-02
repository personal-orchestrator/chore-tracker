import base64
import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from cryptography.x509.verification import Store
from dotenv import dotenv_values
from fastapi import Request
from fastapi.testclient import TestClient
from langchain_core.prompt_values import PromptValue
from langchain_core.runnables import RunnableLambda

# Before the app imports: settings read the environment when first imported
os.environ.setdefault("ALEXA_SKILL_ID", "amzn1.ask.skill.test")
os.environ.setdefault("API_TOKEN", "test-token")
os.environ.setdefault("GROQ_API_KEY", dotenv_values(".env").get("GROQ_API_KEY") or "not-used-the-llm-is-faked")

from app import alexa_verification
from app.alexa_models import AlexaRequest
from app.catalogue import load_catalogue
from app.config import settings
from app.conversation import ChoreTracker
from app.extraction import Extractor
from app.kids import Kid, Kids
from app.main import app, get_tracker, verified_alexa_request
from app.parent_webhook import ParentWebhook
from app.store import Entry, EntryStore

CERT_CHAIN_URL = "https://s3.amazonaws.com/echo.api/echo-api-cert.pem"


def alexa_body(
    intent: str | None = "ReportIntent",
    slots: dict[str, dict[str, Any]] | None = None,
    session_id: str = "session-1",
    skill_id: str | None = None,
    timestamp: datetime | None = None,
    screen: bool = False,
) -> bytes:
    request: dict[str, Any] = {
        "type": "IntentRequest" if intent else "LaunchRequest",
        "requestId": "request-1",
        "timestamp": (timestamp or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "locale": "en-GB",
    }
    if intent:
        request["intent"] = {
            "name": intent,
            "confirmationStatus": "NONE",
            "slots": {name: {"name": name, **slot} for name, slot in (slots or {}).items()},
        }
    application = {"applicationId": skill_id or settings.alexa_skill_id}
    interfaces = {"Alexa.Presentation.APL": {"runtime": {"maxVersion": "2023.2"}}} if screen else {}
    envelope = {
        "version": "1.0",
        "session": {"new": False, "sessionId": session_id, "application": application},
        "context": {"System": {"application": application, "device": {"supportedInterfaces": interfaces}}},
        "request": request,
    }
    return json.dumps(envelope).encode()


@dataclass
class AmazonSigner:
    """Stands in for Amazon: a root CA the verifier trusts, and a signing certificate issued by it."""

    root: x509.Certificate
    signing_key: rsa.RSAPrivateKey
    signing_cert: x509.Certificate

    def headers(self, body: bytes) -> dict[str, str]:
        signature = self.signing_key.sign(body, padding.PKCS1v15(), hashes.SHA256())
        return {"Signature-256": base64.b64encode(signature).decode(), "SignatureCertChainUrl": CERT_CHAIN_URL}

    def chain_pem(self) -> bytes:
        return self.signing_cert.public_bytes(serialization.Encoding.PEM)


def make_cert(
    subject: str,
    key: rsa.RSAPrivateKey,
    issuer: x509.Certificate | None,
    issuer_key: rsa.RSAPrivateKey,
    is_ca: bool,
    domain: str = alexa_verification.SIGNING_CERT_DOMAIN,
    expired: bool = False,
) -> x509.Certificate:
    now = datetime.now(UTC) - timedelta(days=60 if expired else 0)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer.subject if issuer else name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
    )
    if is_ca:
        builder = builder.add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True
        )
    else:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(domain)]), critical=False
        ).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


def make_signer(domain: str = alexa_verification.SIGNING_CERT_DOMAIN, expired: bool = False) -> AmazonSigner:
    root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    root = make_cert("Test Root CA", root_key, None, root_key, is_ca=True)
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signing_cert = make_cert(domain, signing_key, root, root_key, is_ca=False, domain=domain, expired=expired)
    return AmazonSigner(root, signing_key, signing_cert)


def trust(signer: AmazonSigner, monkeypatch: pytest.MonkeyPatch) -> AmazonSigner:
    """Production verification, with the signer's root trusted and its chain served without the network."""
    monkeypatch.setattr(alexa_verification, "trusted_roots", lambda: Store([signer.root]))
    monkeypatch.setattr(alexa_verification, "fetch_cert_chain", lambda url: signer.chain_pem())
    return signer


@pytest.fixture(scope="session")
def amazon() -> AmazonSigner:
    return make_signer()


@pytest.fixture
def trusted_amazon(amazon: AmazonSigner, monkeypatch: pytest.MonkeyPatch) -> AmazonSigner:
    return trust(amazon, monkeypatch)


# Invented names, as in the plan; Zosia is the oldest, so she is "Girl A"
KIDS = [
    Kid(name="Kasia", born=date(2018, 3, 1), aliases=["Kasha"], weekly_goals={date(2026, 12, 13): 20}),
    Kid(name="Zosia", born=date(2014, 5, 2), aliases=["Zosienka", "Sosia"], weekly_goals={date(2026, 12, 13): 40}),
    Kid(name="Ania", born=date(2016, 9, 3), aliases=["Anya"], weekly_goals={date(2026, 12, 13): 30}),
]


@dataclass
class FakeLLM:
    """Stands in for Groq behind the real prompt and parser: replies in order, and records every prompt."""

    replies: list[str | Exception] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    delay_seconds: float = 0

    def reply(self, *entries: dict[str, Any]) -> None:
        self.replies.append(json.dumps({"entries": list(entries)}))

    def __call__(self, prompt: PromptValue) -> str:
        self.prompts.append(prompt.to_string())
        time.sleep(self.delay_seconds)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def chore(
    kids: list[str],
    chore: str,
    detail: str = "",
    level: int | None = None,
    unknown: list[str] | None = None,
    speaker: bool = False,
    minutes: float | None = None,
) -> dict[str, Any]:
    return {
        "kids": kids,
        "chore": chore,
        "detail": detail,
        "level": level,
        "unknown_names": unknown or [],
        "speaker": speaker,
        "minutes": minutes,
    }


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "chores.db"


HA_WEBHOOK_URL = "http://home-assistant.test/api/webhook/chores"
BEARER = {"Authorization": "Bearer test-token"}  # API_TOKEN in tests


@pytest.fixture
def home_assistant() -> list[dict[str, Any]]:
    """What Home Assistant's webhook received."""
    return []


@pytest.fixture(autouse=True)
def tracker(llm: FakeLLM, db_path: Path, home_assistant: list[dict[str, Any]]):
    catalogue = load_catalogue(Path("config/catalogue.yaml"))
    kids = Kids(KIDS)

    def receive(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == HA_WEBHOOK_URL
        home_assistant.append(json.loads(request.content))
        return httpx.Response(200)

    webhook = ParentWebhook(HA_WEBHOOK_URL, httpx.AsyncClient(transport=httpx.MockTransport(receive)))
    tracker = ChoreTracker(
        catalogue, kids, Extractor(RunnableLambda(llm), catalogue, kids.placeholders), EntryStore(db_path), webhook
    )
    app.dependency_overrides[get_tracker] = lambda: tracker
    yield tracker
    app.dependency_overrides.pop(get_tracker)


def add_entry(
    store: EntryStore, kid: str, chore: str, points: float, at: datetime | None = None, status: str = "ok"
) -> None:
    """An entry as reports leave it, for tests about what is done with entries."""
    entry = Entry(
        created_at=(at or datetime.now(UTC)).astimezone(UTC),
        kid=kid,
        chore=chore,
        detail="",
        level=None,
        points=points,
        said_text="",
        extraction_json="{}",
        status=status,
        flagged=False,
        alexa_session_id="s",
        shared_by=1,
    )
    store.add([entry])


def stored(db_path: Path) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM entries ORDER BY id")]


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


async def unverified_alexa_request(request: Request) -> AlexaRequest:
    return AlexaRequest.model_validate_json(await request.body())


@pytest.fixture
def say(client: TestClient):
    """Talks to /alexa as a girl would, with request verification replaced (its own tests use the real one)."""
    app.dependency_overrides[verified_alexa_request] = unverified_alexa_request

    def say(
        report: str | None = None,
        intent: str | None = "ReportIntent",
        kid: str | None = None,
        kid_resolved_to: str | None = None,
        screen: bool = False,
    ) -> dict[str, Any]:
        slots: dict[str, dict[str, Any]] = {
            name: {"value": value} for name, value in (("report", report), ("kid", kid)) if value is not None
        }
        if kid_resolved_to:
            match = {"status": {"code": "ER_SUCCESS_MATCH"}, "values": [{"value": {"name": kid_resolved_to}}]}
            slots["kid"]["resolutions"] = {"resolutionsPerAuthority": [match]}
        response = client.post("/alexa", content=alexa_body(intent=intent, slots=slots, screen=screen))
        assert response.status_code == 200
        return response.json()["response"]

    yield say
    app.dependency_overrides.pop(verified_alexa_request)
