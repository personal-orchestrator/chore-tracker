import base64
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from cryptography.x509.verification import Store
from fastapi.testclient import TestClient

# Before the app imports: settings read the environment when first imported
os.environ.setdefault("ALEXA_SKILL_ID", "amzn1.ask.skill.test")

from app import alexa_verification
from app.config import settings
from app.main import app

CERT_CHAIN_URL = "https://s3.amazonaws.com/echo.api/echo-api-cert.pem"


def alexa_body(
    intent: str | None = "ReportIntent",
    slots: dict[str, str] | None = None,
    session_id: str = "session-1",
    skill_id: str | None = None,
    timestamp: datetime | None = None,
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
            "slots": {name: {"name": name, "value": value} for name, value in (slots or {}).items()},
        }
    application = {"applicationId": skill_id or settings.alexa_skill_id}
    envelope = {
        "version": "1.0",
        "session": {"new": False, "sessionId": session_id, "application": application},
        "context": {"System": {"application": application}},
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


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
