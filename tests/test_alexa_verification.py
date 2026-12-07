from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import alexa_verification
from app.alexa_verification import AlexaVerificationError, check_cert_chain_url
from tests.conftest import AmazonSigner, alexa_body


def post(client: TestClient, body: bytes, headers: dict[str, str]):
    return client.post("/alexa", content=body, headers=headers)


def test_a_correctly_signed_request_is_answered(client: TestClient, trusted_amazon: AmazonSigner):
    body = alexa_body(slots={"report": "zosia unloaded the dishwasher"})

    response = post(client, body, trusted_amazon.headers(body))

    assert response.status_code == 200
    assert response.json()["response"]["outputSpeech"]["text"] == "I heard: zosia unloaded the dishwasher"


def test_a_bad_signature_is_rejected(client: TestClient, trusted_amazon: AmazonSigner):
    body = alexa_body(slots={"report": "zosia unloaded the dishwasher"})
    signed_for_another_body = trusted_amazon.headers(alexa_body(slots={"report": "something else"}))

    assert post(client, body, signed_for_another_body).status_code == 400


def test_an_expired_timestamp_is_rejected(client: TestClient, trusted_amazon: AmazonSigner):
    body = alexa_body(timestamp=datetime.now(UTC) - timedelta(seconds=151))

    assert post(client, body, trusted_amazon.headers(body)).status_code == 400


def test_another_skill_is_rejected(client: TestClient, trusted_amazon: AmazonSigner):
    body = alexa_body(skill_id="amzn1.ask.skill.someone-else")

    assert post(client, body, trusted_amazon.headers(body)).status_code == 400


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
    check_cert_chain_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "https://notamazon.com/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/EcHo.aPi/echo-api-cert.pem",
        "https://s3.amazonaws.com/invalid.path/echo-api-cert.pem",
        "https://s3.amazonaws.com:563/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/echo.api/../other/echo-api-cert.pem",
    ],
)
def test_other_certificate_urls_are_rejected(url: str):
    with pytest.raises(AlexaVerificationError):
        check_cert_chain_url(url)
