"""SMART on FHIR style OAuth 2.0: authorization code with PKCE and resource scopes."""
import base64
import hashlib
import secrets
import time

CLIENTS = {"front-desk-app": "http://localhost:9000/callback", "toolkit-ui": "/"}
_codes: dict[str, dict] = {}
_tokens: dict[str, dict] = {}


def s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize(client_id: str, redirect_uri: str, scope: str, challenge: str) -> str:
    if CLIENTS.get(client_id) != redirect_uri:
        raise ValueError("Unknown client or redirect URI")
    if not challenge:
        raise ValueError("PKCE code_challenge is required")
    code = secrets.token_urlsafe(24)
    _codes[code] = {"client": client_id, "scope": scope, "challenge": challenge, "expires": time.time() + 60}
    return code


def exchange(code: str, client_id: str, verifier: str) -> dict:
    grant = _codes.pop(code, None)  # single use
    if not grant or grant["client"] != client_id or grant["expires"] < time.time():
        raise ValueError("Invalid or expired code")
    if not secrets.compare_digest(s256(verifier), grant["challenge"]):
        raise ValueError("PKCE verification failed")
    token = secrets.token_urlsafe(32)
    _tokens[token] = {"scope": grant["scope"], "expires": time.time() + 3600}
    return {"access_token": token, "token_type": "Bearer", "expires_in": 3600, "scope": grant["scope"]}


def allows(token: str, resource: str) -> bool:
    data = _tokens.get(token)
    if not data or data["expires"] < time.time():
        return False
    return any(s in data["scope"].split() for s in (f"user/{resource}.read", "user/*.read"))
