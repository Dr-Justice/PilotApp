"""FleetTracker desktop OIDC client for RR Pilot App.

Public native client: Authorization Code + PKCE S256, loopback callback,
no embedded client secret. The RR Operations server validates the returned
ID token and exchanges it for a short-lived, per-instance API token.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

ISSUER = "https://auth.reblrac.org/"
CLIENT_ID = "raccoonops-desktop"
REDIRECT_URI = "http://127.0.0.1:43821/callback"
EXCHANGE_URL = "https://raccoonops.org/api/auth/desktop/exchange"
LOGOUT_URL = "https://raccoonops.org/api/auth/desktop/logout"
LOGIN_TIMEOUT_SECONDS = 300


class DesktopOIDCError(RuntimeError):
    pass


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode_segment(segment: str) -> dict:
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception as exc:
        raise DesktopOIDCError("FleetTracker returned a malformed ID token.") from exc


def _request_json(url: str, data=None, timeout=15) -> dict:
    body = None
    headers = {"Accept": "application/json", "User-Agent": "RR-Pilot-App"}
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read()
    try:
        result = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise DesktopOIDCError("FleetTracker returned an invalid response.") from exc
    if not isinstance(result, dict):
        raise DesktopOIDCError("FleetTracker returned an unexpected response.")
    return result


def _decode_id_token_nonce(id_token: str) -> str:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise DesktopOIDCError("FleetTracker did not return a valid ID token.")
    # This is only a client-side nonce consistency check. The RR Operations
    # server independently verifies the token signature and all security claims.
    return str(_decode_segment(parts[1]).get("nonce", ""))


class _CallbackHandler(BaseHTTPRequestHandler):
    expected_state = ""
    result = None
    completed = threading.Event()

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        state = (params.get("state") or [""])[0]
        code = (params.get("code") or [""])[0]
        error = (params.get("error_description") or params.get("error") or [""])[0]
        if parsed.path != "/callback" or not secrets.compare_digest(state, self.expected_state):
            status, message = 400, "Authentication response rejected. You may close this window."
            type(self).result = {"error": "Invalid or missing OIDC state."}
        elif error:
            status, message = 400, "FleetTracker sign-in was not completed. You may close this window."
            type(self).result = {"error": error}
        elif not code:
            status, message = 400, "FleetTracker did not return an authorization code."
            type(self).result = {"error": "Authorization code missing."}
        else:
            status, message = 200, "RR Pilot App sign-in completed. You may close this window and return to the app."
            type(self).result = {"code": code}
        body = ("<!doctype html><html><head><meta charset='utf-8'><title>RR Pilot App</title></head>"
                "<body style='background:#070D12;color:#DCEAF0;font:16px Segoe UI;padding:3rem'>"
                f"<h2>{message}</h2></body></html>").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        type(self).completed.set()

    def log_message(self, _format, *_args):
        return


def account_designation(role: str, is_owner: bool = False) -> str:
    """Return the Pilot App account label without changing operational permissions."""
    return "Owner" if is_owner else str(role or "Member")


def authenticate_desktop() -> dict:
    """Run native OIDC login and exchange the ID token for an RR API token."""
    metadata_url = urllib.parse.urljoin(ISSUER, ".well-known/openid-configuration")
    metadata = _request_json(metadata_url)
    if metadata.get("issuer", "").rstrip("/") + "/" != ISSUER:
        raise DesktopOIDCError("FleetTracker discovery issuer did not match the configured issuer.")
    for key in ("authorization_endpoint", "token_endpoint"):
        if not str(metadata.get(key, "")).startswith("https://"):
            raise DesktopOIDCError(f"FleetTracker discovery document has an invalid {key}.")

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": "openid",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    authorization_url = metadata["authorization_endpoint"] + "?" + query

    class CallbackServer(HTTPServer):
        allow_reuse_address = True

    handler = type("BoundCallbackHandler", (_CallbackHandler,), {
        "expected_state": state, "result": None, "completed": threading.Event()
    })
    try:
        server = CallbackServer(("127.0.0.1", 43821), handler)
    except OSError as exc:
        raise DesktopOIDCError("Could not open the local FleetTracker callback port 43821. Close any other Pilot App login and try again.") from exc
    server.timeout = 1
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    try:
        worker.start()
        if not webbrowser.open(authorization_url, new=1, autoraise=True):
            raise DesktopOIDCError("Could not open the browser. Set a default browser and try again.")
        if not handler.completed.wait(LOGIN_TIMEOUT_SECONDS):
            raise DesktopOIDCError("FleetTracker sign-in timed out.")
        result = handler.result or {}
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)

    if result.get("error"):
        raise DesktopOIDCError(str(result["error"]))
    code = result.get("code")
    if not code:
        raise DesktopOIDCError("FleetTracker did not return an authorization code.")

    token_response = _request_json(metadata["token_endpoint"], {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "code": code,
        "code_verifier": verifier,
    })
    id_token = token_response.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise DesktopOIDCError("FleetTracker did not return an ID token.")
    if not secrets.compare_digest(_decode_id_token_nonce(id_token), nonce):
        raise DesktopOIDCError("FleetTracker ID token nonce did not match this login request.")

    # The server verifies the JWT signature, issuer, desktop audience, expiry,
    # and subject before issuing any RR Operations credentials.
    exchange = _request_json(EXCHANGE_URL, {"id_token": id_token}, timeout=20)
    access_token = exchange.get("access_token")
    expires_in = exchange.get("expires_in")
    if not isinstance(access_token, str) or not access_token:
        raise DesktopOIDCError(str(exchange.get("error", "RR Operations did not issue an application token.")))
    if not isinstance(expires_in, (int, float)) or expires_in <= 0:
        raise DesktopOIDCError("RR Operations returned an invalid application-token lifetime.")
    # The server must bind this opaque token to the FleetTracker (issuer, sub)
    # identity. Require the subject in the exchange response as an explicit
    # consistency signal; never substitute callsign or a client-supplied ID.
    subject = exchange.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        raise DesktopOIDCError("RR Operations did not confirm the FleetTracker subject for this session.")
    return {
        "access_token": access_token,
        "expires_in": int(expires_in),
        "callsign": exchange.get("callsign"),
        "role": exchange.get("role", "Member"),
        "is_owner": bool(exchange.get("is_owner", False)),
        "subject": subject.strip(),
    }


def revoke_desktop_session(access_token: str) -> None:
    if not access_token:
        return
    body = json.dumps({}).encode("utf-8")
    request = urllib.request.Request(
        LOGOUT_URL, data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + access_token},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        response.read()
