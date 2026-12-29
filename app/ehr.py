"""EHR connector over FHIR R4: open read, or SMART on FHIR standalone launch with PKCE."""
import re
import secrets
from urllib.parse import urlencode

import httpx

from . import auth

# Fixed list, so a request can never point the service at another host
SERVERS = {
    "open": "https://r4.smarthealthit.org",
    "smart": "https://launch.smarthealthit.org/v/r4/fhir",
}
CLIENT_ID = "healthcare-toolkit"
SCOPE = "launch/patient openid fhirUser patient/*.read"
RELATED = ("Encounter", "Coverage", "Appointment", "Observation")
transport: httpx.BaseTransport | None = None  # replaced in tests
_pending: dict[str, dict] = {}
_session: dict[str, str] = {}


def _client() -> httpx.Client:
    return httpx.Client(transport=transport, timeout=20, follow_redirects=True,
                        headers={"Accept": "application/fhir+json, application/json"})


def _get(server: str, path: str, params: dict | None = None) -> dict:
    if server not in SERVERS:
        raise ValueError("Unknown EHR server")
    headers = {}
    if server == "smart":
        if "token" not in _session:
            raise PermissionError("Connect with SMART on FHIR first")
        headers["Authorization"] = f"Bearer {_session['token']}"
    with _client() as client:
        response = client.get(f"{SERVERS[server]}/{path}", params=params, headers=headers)
    response.raise_for_status()
    return response.json()


def start_launch(redirect_uri: str) -> str:
    """Returns the EHR's authorization URL."""
    with _client() as client:
        config = client.get(f"{SERVERS['smart']}/.well-known/smart-configuration").raise_for_status().json()
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    _pending[state] = {"verifier": verifier, "redirect_uri": redirect_uri, "token_url": config["token_endpoint"]}
    query = urlencode({"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect_uri,
                       "scope": SCOPE, "state": state, "aud": SERVERS["smart"],
                       "code_challenge": auth.s256(verifier), "code_challenge_method": "S256"})
    return f"{config['authorization_endpoint']}?{query}"


def finish_launch(code: str, state: str) -> str:
    """Exchanges the code for a token and returns the patient chosen at launch."""
    pending = _pending.pop(state, None)
    if not pending:
        raise ValueError("Unknown or reused state")
    with _client() as client:
        token = client.post(pending["token_url"], data={
            "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID,
            "redirect_uri": pending["redirect_uri"], "code_verifier": pending["verifier"],
        }).raise_for_status().json()
    _session["token"] = token["access_token"]
    return token.get("patient", "")


def _entries(bundle: dict, resource: str) -> list[dict]:
    return [e["resource"] for e in bundle.get("entry", []) if e.get("resource", {}).get("resourceType") == resource]


def search_patients(server: str, name: str = "") -> list[dict]:
    params = {"_count": 10, **({"name": name} if name else {})}
    return _entries(_get(server, "Patient", params), "Patient")


def fetch_record(server: str, patient_id: str) -> list[dict]:
    """The patient plus related resources the EHR is willing to share."""
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", patient_id):
        raise ValueError("Invalid patient id")
    resources = [_get(server, f"Patient/{patient_id}")]
    for kind in RELATED:
        try:
            resources += _entries(_get(server, kind, {"patient": patient_id, "_count": 10}), kind)
        except httpx.HTTPStatusError:
            continue  # not supported or not permitted by this EHR
    return resources
