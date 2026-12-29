"""EHR connector over FHIR R4: open read, or SMART on FHIR standalone launch with PKCE."""
import base64
import json
import re
import secrets
from urllib.parse import urlencode

import httpx

from . import auth

# The SMART launcher reads its simulation settings from the URL: a base64url JSON array.
# 3 = patient standalone launch, 0 = public client, 1 = PKCE checked when sent
_LAUNCH = [3, "", "", "AUTO", 0, 0, 0, "", "", "", "", "", "", "", 0, 1, ""]
_SIM = base64.urlsafe_b64encode(json.dumps(_LAUNCH, separators=(",", ":")).encode()).rstrip(b"=").decode()

# Fixed list, so a request can never point the service at another host
SERVERS = {
    "open": "https://r4.smarthealthit.org",
    "smart": f"https://launch.smarthealthit.org/v/r4/sim/{_SIM}/fhir",
}
CLIENT_ID = "healthcare-toolkit"
SCOPE = "launch/patient openid fhirUser patient/*.read"
RELATED = ("Encounter", "Coverage", "Appointment", "Observation")
transport: httpx.BaseTransport | None = None  # replaced in tests


def _client() -> httpx.Client:
    return httpx.Client(transport=transport, timeout=20, follow_redirects=True,
                        headers={"Accept": "application/fhir+json, application/json"})


def _get(server: str, path: str, params: dict | None = None, token: str = "") -> dict:
    if server not in SERVERS:
        raise ValueError("Unknown EHR server")
    headers = {}
    if server == "smart":
        if not token:
            raise PermissionError("Connect with SMART on FHIR first")
        headers["Authorization"] = f"Bearer {token}"
    with _client() as client:
        response = client.get(f"{SERVERS[server]}/{path}", params=params, headers=headers)
    response.raise_for_status()
    return response.json()


def _config(client: httpx.Client) -> dict:
    return client.get(f"{SERVERS['smart']}/.well-known/smart-configuration").raise_for_status().json()


def start_launch(redirect_uri: str) -> tuple[str, str, str]:
    """Returns the EHR's authorization URL, plus the state and PKCE verifier to keep in the browser."""
    with _client() as client:
        config = _config(client)
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    query = urlencode({"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect_uri,
                       "scope": SCOPE, "state": state, "aud": SERVERS["smart"],
                       "code_challenge": auth.s256(verifier), "code_challenge_method": "S256"})
    return f"{config['authorization_endpoint']}?{query}", state, verifier


def finish_launch(code: str, verifier: str, redirect_uri: str) -> tuple[str, str]:
    """Exchanges the code for a token. Returns the patient chosen at launch and the token."""
    with _client() as client:
        token = client.post(_config(client)["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID,
            "redirect_uri": redirect_uri, "code_verifier": verifier,
        }).raise_for_status().json()
    return token.get("patient", ""), token["access_token"]


def _entries(bundle: dict, resource: str) -> list[dict]:
    return [e["resource"] for e in bundle.get("entry", []) if e.get("resource", {}).get("resourceType") == resource]


def search_patients(server: str, name: str = "", token: str = "") -> list[dict]:
    params = {"_count": 10, **({"name": name} if name else {})}
    return _entries(_get(server, "Patient", params, token), "Patient")


def fetch_record(server: str, patient_id: str, token: str = "") -> list[dict]:
    """The patient plus related resources the EHR is willing to share."""
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", patient_id):
        raise ValueError("Invalid patient id")
    resources = [_get(server, f"Patient/{patient_id}", token=token)]
    for kind in RELATED:
        try:
            resources += _entries(_get(server, kind, {"patient": patient_id, "_count": 10}, token), kind)
        except httpx.HTTPStatusError:
            continue  # not supported or not permitted by this EHR
    return resources
