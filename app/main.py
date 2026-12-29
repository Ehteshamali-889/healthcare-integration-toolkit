"""FastAPI service: HL7 intake, FHIR read API with scopes, eligibility, claims and remittance."""
from pathlib import Path
from urllib.parse import urlencode

import httpx

from fastapi import Body, Cookie, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from . import audit, auth, billing, deid, ehr, hl7, x12

app = FastAPI(title="Healthcare Integration Toolkit")
STORE: dict[str, dict[str, dict]] = {r: {} for r in ("Patient", "Appointment", "Coverage", "Encounter", "Observation")}
PRIOR_AUTHS: dict[tuple[str, str], dict] = {}


@app.exception_handler(HTTPException)
def http_error(request: Request, error: HTTPException):
    if not request.url.path.startswith("/fhir/"):
        return JSONResponse({"detail": error.detail}, error.status_code)
    # FHIR clients expect errors as an OperationOutcome
    code = {401: "security", 404: "not-found"}.get(error.status_code, "processing")
    return JSONResponse({"resourceType": "OperationOutcome",
                         "issue": [{"severity": "error", "code": code, "diagnostics": str(error.detail)}]},
                        error.status_code)


def belongs_to(resource: dict, patient: str) -> bool:
    if resource["resourceType"] == "Patient":
        return resource["id"] == patient
    links = [resource.get("subject"), resource.get("beneficiary"), resource.get("patient")]
    links += [p.get("actor") for p in resource.get("participant", [])]
    return any(link and link.get("reference") == f"Patient/{patient}" for link in links)


@app.get("/fhir/metadata")
def capability_statement():
    resources = [{"type": name, "interaction": [{"code": "read"}, {"code": "search-type"}]} for name in STORE]
    return {"resourceType": "CapabilityStatement", "status": "active", "kind": "instance", "fhirVersion": "4.0.1",
            "date": "2026-12-29", "format": ["json"], "rest": [{"mode": "server", "resource": resources}]}


@app.get("/.well-known/smart-configuration")
def smart_configuration():
    return {"authorization_endpoint": "/auth/authorize", "token_endpoint": "/auth/token",
            "code_challenge_methods_supported": ["S256"], "scopes_supported": ["user/*.read"]}


@app.get("/auth/authorize")
def authorize(client_id: str, redirect_uri: str, scope: str, code_challenge: str, state: str,
              response_type: str = "code", code_challenge_method: str = "S256"):
    if response_type != "code" or code_challenge_method != "S256":
        raise HTTPException(400, "Only the code flow with S256 is supported")
    try:
        code = auth.authorize(client_id, redirect_uri, scope, code_challenge)
    except ValueError as error:
        raise HTTPException(400, str(error))
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}", 302)


@app.post("/auth/token")
def token(code: str = Form(), client_id: str = Form(), code_verifier: str = Form()):
    try:
        return auth.exchange(code, client_id, code_verifier)
    except ValueError as error:
        raise HTTPException(400, str(error))


def scoped(resource: str, authorization: str = Header("")):
    if resource not in STORE:
        raise HTTPException(404, "Unsupported resource")
    if not auth.allows(authorization.removeprefix("Bearer "), resource):
        raise HTTPException(401, "Missing token or scope")
    return resource


@app.get("/fhir/{resource}")
def search(resource: str = Depends(scoped), patient: str = ""):
    found = [r for r in STORE[resource].values() if not patient or belongs_to(r, patient)]
    audit.record("api-client", "search", f"{resource}?patient={patient}" if patient else resource)
    return {"resourceType": "Bundle", "type": "searchset", "total": len(found),
            "entry": [{"resource": r} for r in found]}


@app.get("/fhir/{resource}/{rid}")
def read(rid: str, resource: str = Depends(scoped)):
    if rid not in STORE[resource]:
        raise HTTPException(404, "Not found")
    audit.record("api-client", "read", f"{resource}/{rid}")
    return STORE[resource][rid]


@app.get("/audit")
def audit_log(authorization: str = Header("")):
    if not auth.allows(authorization.removeprefix("Bearer "), "AuditEvent"):
        raise HTTPException(401, "Missing token or scope")
    return audit.LOG[-100:]


@app.post("/hl7")
def receive_hl7(message: str = Body(media_type="text/plain")):
    try:
        resources = hl7.to_fhir(message)
    except ValueError as error:
        raise HTTPException(400, str(error))
    for r in resources:
        # A scheduling message carries less demographics, so merge instead of replacing
        STORE[r["resourceType"]].setdefault(r["id"], {}).update({k: v for k, v in r.items() if v})
    stored = [f"{r['resourceType']}/{r['id']}" for r in resources]
    audit.record("hl7-intake", "create", ", ".join(stored))
    return {"stored": stored}


@app.post("/eligibility/response")
def eligibility(edi: str = Body(media_type="text/plain")):
    return x12.parse_271(edi)


@app.post("/remittance")
def remittance(edi: str = Body(media_type="text/plain")):
    return [{**claim, "balanced": billing.balanced(claim), "tasks": billing.triage(claim)}
            for claim in x12.parse_835(edi)]


@app.post("/redact")
def redact(text: str = Body(media_type="text/plain")):
    names = tuple(part for p in STORE["Patient"].values() for n in p.get("name", [])
                  for part in (n.get("family", ""), *n.get("given", [])))
    audit.record("api-client", "redact", f"{len(text)} characters")
    return {"text": deid.redact(text, names)}


ROOT = Path(__file__).parent
EXAMPLES = {"adt": "adt_a04.hl7", "siu": "siu_s12.hl7", "oru": "oru_r01.hl7", "271": "271.edi", "835": "835.edi"}


class Member(BaseModel):
    payer: str
    payer_id: str
    npi: str
    last: str
    first: str
    member: str
    dob: str


class Claim(Member):
    claim_id: str
    gender: str
    diagnosis: str
    cpt: str
    charge: float


class Appeal(BaseModel):
    payer: str
    claim_id: str
    code: str
    meaning: str
    amount: float


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/examples/{name}", response_class=PlainTextResponse)
def example(name: str):
    if name not in EXAMPLES:
        raise HTTPException(404, "Not found")
    return (ROOT.parent / "data" / EXAMPLES[name]).read_text()


@app.post("/eligibility/request", response_class=PlainTextResponse)
def eligibility_request(m: Member):
    return x12.build_270(m.payer, m.payer_id, m.npi, m.last, m.first, m.member, m.dob)


@app.post("/claims")
def claim(c: Claim):
    problems = billing.validate_claim(c.npi, c.diagnosis, c.cpt, c.charge)
    if problems:
        raise HTTPException(400, "; ".join(problems))
    needed = billing.needs_prior_auth(c.cpt)
    number = PRIOR_AUTHS.get((c.member, c.cpt), {}).get("number", "")
    edi = x12.build_837p(c.claim_id, c.npi, c.payer, c.payer_id, c.last, c.first, c.member, c.dob, c.gender,
                         c.diagnosis, [(c.cpt, c.charge)], number if needed else "")
    return {"edi": edi, "prior_authorization_required": needed, "hold": needed and not number}


class PriorAuth(BaseModel):
    member: str
    cpt: str
    number: str = ""  # filled in when the payer approves


@app.post("/priorauth")
def prior_auth(request: PriorAuth):
    if not billing.needs_prior_auth(request.cpt):
        return {"status": "not required"}
    record = {"status": "approved" if request.number else "pending", "number": request.number}
    PRIOR_AUTHS[(request.member, request.cpt)] = record
    return record


@app.post("/appeal", response_class=PlainTextResponse)
def appeal(a: Appeal):
    return billing.appeal_letter(a.model_dump(), a.payer)


def ehr_call(action, *args):
    try:
        return action(*args)
    except PermissionError as error:
        raise HTTPException(401, str(error))
    except ValueError as error:
        raise HTTPException(400, str(error))
    except (httpx.HTTPError, KeyError):
        raise HTTPException(502, "The EHR server did not answer as expected")


def store(resources: list[dict]) -> list[str]:
    for r in resources:
        STORE[r["resourceType"]][r["id"]] = r
    audit.record("ehr-import", "create", ", ".join(f"{r['resourceType']}/{r['id']}" for r in resources))
    return [f"{r['resourceType']}/{r['id']}" for r in resources]


@app.get("/ehr/patients")
def ehr_patients(server: str = "open", name: str = "", smart_token: str = Cookie("")):
    return ehr_call(ehr.search_patients, server, name, smart_token)


@app.post("/ehr/import/{patient_id}")
def ehr_import(patient_id: str, server: str = "open", smart_token: str = Cookie("")):
    return {"stored": store(ehr_call(ehr.fetch_record, server, patient_id, smart_token))}


def callback_url(request: Request) -> str:
    url = str(request.url_for("ehr_callback"))
    # Behind a host's proxy the request can look like plain http
    if request.headers.get("x-forwarded-proto") == "https":
        url = url.replace("http://", "https://", 1)
    return url


# The sign-in state lives in HttpOnly cookies: it survives serverless instances and is private to each browser
@app.get("/ehr/connect")
def ehr_connect(request: Request):
    redirect_uri = callback_url(request)
    url, state, verifier = ehr_call(ehr.start_launch, redirect_uri)
    response = RedirectResponse(url, 302)
    response.set_cookie("smart_pending", f"{state}.{verifier}", max_age=600, httponly=True, samesite="lax",
                        secure=redirect_uri.startswith("https"))
    return response


@app.get("/ehr/callback", name="ehr_callback")
def ehr_callback(request: Request, state: str = "", code: str = "", error: str = "", error_description: str = "",
                 smart_pending: str = Cookie("")):
    if error or not code:
        # The EHR refused the sign-in: show its reason on the screen
        return RedirectResponse(f"/?{urlencode({'ehr_error': error_description or error or 'No code returned'})}", 302)
    expected, _, verifier = smart_pending.partition(".")
    if not expected or state != expected:
        raise HTTPException(400, "Unknown or reused state")
    redirect_uri = callback_url(request)
    patient, token = ehr_call(ehr.finish_launch, code, verifier, redirect_uri)
    if patient:
        store(ehr_call(ehr.fetch_record, "smart", patient, token))
    response = RedirectResponse(f"/?{urlencode({'connected': patient})}", 302)
    response.delete_cookie("smart_pending")
    response.set_cookie("smart_token", token, max_age=3600, httponly=True, samesite="lax",
                        secure=redirect_uri.startswith("https"))
    return response
