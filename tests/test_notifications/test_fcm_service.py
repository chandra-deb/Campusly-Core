"""FCM HTTP v1 sender tests with a synthetic service-account key and mock HTTP."""

import json
from urllib.parse import parse_qs

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import pytest
from jose import jwt

from app.core.config import settings
from app.services import fcm_service
from app.services.fcm_service import FcmSendSummary, reset_fcm_cache, send_fcm_notification


@pytest.fixture(scope="module")
def synthetic_private_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


@pytest.fixture(autouse=True)
def _reset_fcm_state():
    reset_fcm_cache()
    yield
    reset_fcm_cache()


def _credentials_file(tmp_path, private_key: str) -> str:
    path = tmp_path / "fcm-service-account.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": "campusly-bc142",
                "private_key_id": "key-id-123",
                "private_key": private_key,
                "client_email": "push@campusly-bc142.iam.gserviceaccount.com",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def _configure(monkeypatch, path: str, **overrides):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    monkeypatch.setattr(settings, "FCM_SERVICE_ACCOUNT_FILE", path)
    monkeypatch.setattr(settings, "FCM_PROJECT_ID", "")
    monkeypatch.setattr(settings, "FCM_OAUTH_TOKEN_URL", "https://oauth.example.test/token")
    monkeypatch.setattr(settings, "FCM_API_BASE_URL", "https://fcm.example.test")
    monkeypatch.setattr(settings, "FCM_REQUEST_TIMEOUT_SEC", 1.0)
    for key, value in overrides.items():
        monkeypatch.setattr(settings, key, value)


def _patch_http(monkeypatch, handler):
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(fcm_service.httpx, "AsyncClient", factory)


async def test_disabled_makes_no_http_requests(monkeypatch, tmp_path, synthetic_private_key):
    _configure(monkeypatch, _credentials_file(tmp_path, synthetic_private_key))
    monkeypatch.setattr(settings, "FCM_ENABLED", False)
    calls = []
    _patch_http(monkeypatch, lambda request: calls.append(request) or httpx.Response(500))

    summary = await send_fcm_notification(
        ["token-1"], title="Title", body="Body", data={"type": "activity_reminder", "activity_id": "7"}
    )

    assert summary == FcmSendSummary(requested=1, skipped=1)
    assert calls == []


async def test_missing_or_invalid_credentials_are_logged_not_raised(monkeypatch, tmp_path):
    missing = str(tmp_path / "missing.json")
    _configure(monkeypatch, missing)
    calls = []
    _patch_http(monkeypatch, lambda request: calls.append(request) or httpx.Response(500))
    summary = await send_fcm_notification(["token-1"], title="T", body="B")
    assert summary.failed == 1
    assert calls == []

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"type": "authorized_user"}), encoding="utf-8")
    _configure(monkeypatch, str(bad))
    summary = await send_fcm_notification(["token-1"], title="T", body="B")
    assert summary.failed == 1
    assert calls == []


async def test_posts_oauth_assertion_then_data_only_fcm_message(
    monkeypatch, tmp_path, synthetic_private_key
):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)
    requests = []
    token_url = "https://oauth.example.test/token"
    fcm_url = "https://fcm.example.test/v1/projects/campusly-bc142/messages:send"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if str(request.url) == token_url:
            return httpx.Response(
                200, json={"access_token": "access-123", "expires_in": 3600}
            )
        return httpx.Response(200, json={"name": "projects/campusly-bc142/messages/abc"})

    _patch_http(monkeypatch, handler)

    summary = await send_fcm_notification(
        ["fcm-token-abc"],
        title="Registration update",
        body='You were promoted for "Hackathon".',
        data={"type": "waitlist_promoted", "activity_id": "42"},
    )

    assert summary.sent == 1
    assert summary.failed == 0
    assert summary.invalid_tokens == []
    assert len(requests) == 2

    oauth_request = requests[0]
    assert oauth_request.method == "POST"
    form = parse_qs(oauth_request.content.decode("utf-8"))
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    assertion = form["assertion"][0]
    assert len(assertion.split(".")) == 3
    unverified_header = jwt.get_unverified_header(assertion)
    assert unverified_header["alg"] == "RS256"
    assert unverified_header["kid"] == "key-id-123"
    claims = jwt.get_unverified_claims(assertion)
    assert claims["iss"] == "push@campusly-bc142.iam.gserviceaccount.com"
    assert claims["scope"] == fcm_service.FCM_SCOPE
    assert claims["aud"] == token_url
    assert claims["exp"] > claims["iat"]
    # The synthetic private key actually signed the assertion.
    public_key = serialization.load_pem_private_key(
        synthetic_private_key.encode("utf-8"), password=None
    ).public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    verified = jwt.decode(
        assertion,
        public_key,
        algorithms=["RS256"],
        audience=token_url,
    )
    assert verified["iss"] == claims["iss"]

    fcm_request = requests[1]
    assert str(fcm_request.url) == fcm_url
    assert fcm_request.headers["authorization"] == "Bearer access-123"
    body = json.loads(fcm_request.content)
    message = body["message"]
    assert message["token"] == "fcm-token-abc"
    assert message["android"] == {"priority": "HIGH"}
    assert "notification" not in message
    assert message["data"] == {
        "type": "waitlist_promoted",
        "activity_id": "42",
        "title": "Registration update",
        "body": 'You were promoted for "Hackathon".',
    }
    assert all(isinstance(value, str) for value in message["data"].values())


async def test_access_token_is_cached_between_sends(monkeypatch, tmp_path, synthetic_private_key):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)
    urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "oauth.example.test" in str(request.url):
            return httpx.Response(200, json={"access_token": "cached-token", "expires_in": 3600})
        return httpx.Response(200, json={"name": "ok"})

    _patch_http(monkeypatch, handler)
    await send_fcm_notification(["token-1"], title="T1", body="B1")
    await send_fcm_notification(["token-2"], title="T2", body="B2")

    assert sum("oauth.example.test" in url for url in urls) == 1
    assert sum("fcm.example.test" in url for url in urls) == 2


async def test_project_id_override_changes_fcm_url(monkeypatch, tmp_path, synthetic_private_key):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path, FCM_PROJECT_ID="override-project")
    urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "oauth.example.test" in str(request.url):
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        return httpx.Response(200, json={"name": "ok"})

    _patch_http(monkeypatch, handler)
    await send_fcm_notification(["token-1"], title="T", body="B")

    assert "https://fcm.example.test/v1/projects/override-project/messages:send" in urls


@pytest.mark.parametrize(
    "status_code,body",
    [
        (
            404,
            {
                "error": {
                    "code": 404,
                    "status": "NOT_FOUND",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                            "errorCode": "UNREGISTERED",
                        }
                    ],
                }
            },
        ),
        (
            400,
            {
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "The registration token is not a valid FCM registration token",
                }
            },
        ),
    ],
)
async def test_unregistered_and_invalid_tokens_are_reported(
    monkeypatch, tmp_path, synthetic_private_key, status_code, body
):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth.example.test" in str(request.url):
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        return httpx.Response(status_code, json=body)

    _patch_http(monkeypatch, handler)
    summary = await send_fcm_notification(["dead-token"], title="T", body="B")

    assert summary.sent == 0
    assert summary.failed == 1
    assert summary.invalid_tokens == ["dead-token"]


async def test_unrelated_bad_request_does_not_delete_token(monkeypatch, tmp_path, synthetic_private_key):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth.example.test" in str(request.url):
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT", "message": "Invalid JSON payload"}})

    _patch_http(monkeypatch, handler)
    summary = await send_fcm_notification(["token-1"], title="T", body="B")

    assert summary.failed == 1
    assert summary.invalid_tokens == []


async def test_server_and_network_errors_never_raise(monkeypatch, tmp_path, synthetic_private_key):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)
    mode = {"network": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth.example.test" in str(request.url):
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        if mode["network"]:
            raise httpx.ConnectError("offline")
        return httpx.Response(503, text="unavailable")

    _patch_http(monkeypatch, handler)
    summary = await send_fcm_notification(["token-1"], title="T", body="B")
    assert summary.failed == 1 and summary.invalid_tokens == []

    mode["network"] = True
    summary = await send_fcm_notification(["token-1"], title="T", body="B")
    assert summary.failed == 1 and summary.invalid_tokens == []


async def test_oauth_failure_does_not_call_fcm(monkeypatch, tmp_path, synthetic_private_key):
    path = _credentials_file(tmp_path, synthetic_private_key)
    _configure(monkeypatch, path)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500, text="oauth down")

    _patch_http(monkeypatch, handler)
    summary = await send_fcm_notification(["token-1"], title="T", body="B")
    assert summary.failed == 1
    assert len(calls) == 1
