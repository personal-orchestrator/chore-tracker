"""Checks that a request to /alexa really comes from Alexa and from our skill.

The endpoint is public (Tailscale Funnel), so these are the checks Amazon requires of a self-hosted skill:
https://developer.amazon.com/en-US/docs/alexa/custom-skills/host-a-custom-skill-as-a-web-service.html
"""

import base64
import binascii
import http.client
import posixpath
import urllib.request
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import urlsplit

import certifi
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

MAX_REQUEST_AGE = timedelta(seconds=150)
CERT_HOST = "s3.amazonaws.com"
CERT_PATH_PREFIX = "/echo.api/"
SIGNING_CERT_DOMAIN = "echo-api.amazon.com"
CERT_DOWNLOAD_TIMEOUT_SECONDS = 3


class AlexaVerificationError(Exception):
    pass


def check_skill_id(application_id: str, expected: str) -> None:
    if application_id != expected:
        raise AlexaVerificationError("request is for another skill")


def check_timestamp(timestamp: datetime, now: datetime) -> None:
    if abs(now - timestamp) > MAX_REQUEST_AGE:
        raise AlexaVerificationError("request timestamp is too old or in the future")


def check_signature(body: bytes, signature_b64: str, cert_chain_url: str, now: datetime) -> None:
    signing_cert = verified_signing_cert(canonical_cert_chain_url(cert_chain_url), now)
    public_key = signing_cert.public_key()
    if not isinstance(public_key, rsa.RSAPublicKey):
        raise AlexaVerificationError("signing certificate does not hold an RSA key")
    try:
        public_key.verify(base64.b64decode(signature_b64), body, padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, binascii.Error) as e:
        raise AlexaVerificationError("signature does not match the body") from e


def verified_signing_cert(cert_chain_url: str, now: datetime) -> x509.Certificate:
    try:
        leaf, *intermediates = x509.load_pem_x509_certificates(fetch_cert_chain(cert_chain_url))
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise AlexaVerificationError("certificate chain could not be fetched or read") from e
    verifier = PolicyBuilder().store(trusted_roots()).time(now).build_server_verifier(x509.DNSName(SIGNING_CERT_DOMAIN))
    try:
        verifier.verify(leaf, intermediates)
    except VerificationError as e:
        raise AlexaVerificationError(f"signing certificate is not trusted: {e}") from e
    return leaf


def canonical_cert_chain_url(url: str) -> str:
    """The URL to fetch the chain from, rebuilt from the checked parts so that nothing else in it is used."""
    try:
        parts = urlsplit(url)
        is_amazons = (
            parts.scheme.lower() == "https"
            and (parts.hostname or "").lower() == CERT_HOST
            and parts.port in (None, 443)
        )
    except ValueError as e:  # a malformed host or port
        raise AlexaVerificationError("certificate chain URL is malformed") from e
    path = posixpath.normpath(parts.path)
    if not is_amazons or not path.startswith(CERT_PATH_PREFIX):
        raise AlexaVerificationError("certificate chain URL is not Amazon's")
    return f"https://{CERT_HOST}{path}"


@lru_cache(maxsize=8)  # Amazon reuses one chain for months; a re-fetch per request would cost latency
def fetch_cert_chain(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=CERT_DOWNLOAD_TIMEOUT_SECONDS) as response:
        return response.read()


@lru_cache(maxsize=1)
def trusted_roots() -> Store:
    with open(certifi.where(), "rb") as f:
        return Store(x509.load_pem_x509_certificates(f.read()))
