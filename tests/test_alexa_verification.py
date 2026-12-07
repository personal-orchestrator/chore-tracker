from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import alexa_verification
from app.alexa_verification import AlexaVerificationError, canonical_cert_chain_url
from tests.conftest import AmazonSigner, FakeLLM, alexa_body, chore, make_signer, stored, trust

REPORT = {"report": {"value": "zosia unloaded the dishwasher"}}


@pytest.fixture
def llm_ready(llm: FakeLLM) -> FakeLLM:
    """A report the LLM would turn into an entry, if verification ever let the request through."""
    llm.reply(chore(["Girl A"], "dishwasher_unload"))
    return llm


def post(client: TestClient, body: bytes, headers: dict[str, str]):
    return client.post("/alexa", content=body, headers=headers)


def test_a_correctly_signed_request_is_answered(
    client: TestClient, trusted_amazon: AmazonSigner, llm: FakeLLM, db_path: Path
):
    llm.reply(chore(["Girl A"], "dishwasher_unload"))
    body = alexa_body(slots=REPORT)

    response = post(client, body, trusted_amazon.headers(body))

    assert response.status_code == 200
    assert len(stored(db_path)) == 1


def test_a_bad_signature_is_rejected_and_nothing_is_stored(
    client: TestClient, trusted_amazon: AmazonSigner, llm: FakeLLM, db_path: Path
):
    llm.reply(chore(["Girl A"], "dishwasher_unload"))
    body = alexa_body(slots=REPORT)
    signed_for_another_body = trusted_amazon.headers(alexa_body(slots={"report": {"value": "something else"}}))

    assert post(client, body, signed_for_another_body).status_code == 400
    assert llm.prompts == []
    assert stored(db_path) == []


@pytest.mark.parametrize("age", [timedelta(seconds=151), timedelta(seconds=-151)])
def test_a_timestamp_out_of_range_is_rejected_and_nothing_is_stored(
    client: TestClient, trusted_amazon: AmazonSigner, age: timedelta, llm_ready: FakeLLM, db_path: Path
):
    body = alexa_body(slots=REPORT, timestamp=datetime.now(UTC) - age)

    assert post(client, body, trusted_amazon.headers(body)).status_code == 400
    assert llm_ready.prompts == []
    assert stored(db_path) == []


def test_a_timestamp_without_a_timezone_is_rejected(client: TestClient, trusted_amazon: AmazonSigner):
    body = alexa_body().replace(b'Z"', b'"')

    assert post(client, body, trusted_amazon.headers(body)).status_code == 400


@pytest.mark.parametrize("signer", [make_signer(domain="evil.example.com"), make_signer(expired=True)])
def test_a_certificate_for_another_domain_or_expired_is_rejected(
    client: TestClient, signer: AmazonSigner, monkeypatch: pytest.MonkeyPatch
):
    trust(signer, monkeypatch)
    body = alexa_body()

    assert post(client, body, signer.headers(body)).status_code == 400


def test_another_skill_is_rejected_and_nothing_is_stored(
    client: TestClient, trusted_amazon: AmazonSigner, llm_ready: FakeLLM, db_path: Path
):
    body = alexa_body(slots=REPORT, skill_id="amzn1.ask.skill.someone-else")

    assert post(client, body, trusted_amazon.headers(body)).status_code == 400
    assert llm_ready.prompts == []
    assert stored(db_path) == []


def test_missing_signature_headers_are_rejected(client: TestClient, trusted_amazon: AmazonSigner):
    assert post(client, alexa_body(), {}).status_code == 400


def test_a_certificate_not_chaining_to_a_trusted_root_is_rejected(
    client: TestClient, amazon: AmazonSigner, monkeypatch: pytest.MonkeyPatch
):
    # The real trust store, which does not hold the test root
    monkeypatch.setattr(alexa_verification, "fetch_cert_chain", lambda url: amazon.chain_pem())
    body = alexa_body()

    assert post(client, body, amazon.headers(body)).status_code == 400


@pytest.mark.parametrize(
    "url",
    [
        "https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com:443/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/echo.api/../echo.api/echo-api-cert.pem",
        "HTTPS://S3.AMAZONAWS.COM/echo.api/echo-api-cert.pem",
    ],
)
def test_amazons_certificate_urls_are_accepted(url: str):
    assert canonical_cert_chain_url(url) == "https://s3.amazonaws.com/echo.api/echo-api-cert.pem"


@pytest.mark.parametrize(
    "url",
    [
        "http://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "https://notamazon.com/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/EcHo.aPi/echo-api-cert.pem",
        "https://s3.amazonaws.com/invalid.path/echo-api-cert.pem",
        "https://s3.amazonaws.com:563/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/echo.api/../other/echo-api-cert.pem",
        "https://s3.amazonaws.com:abc/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com:99999/echo.api/echo-api-cert.pem",
        "https://[s3.amazonaws.com/echo.api/echo-api-cert.pem",
    ],
)
def test_other_certificate_urls_are_rejected(url: str):
    with pytest.raises(AlexaVerificationError):
        canonical_cert_chain_url(url)
