"""FastAPI service: HL7 intake, FHIR read API with scopes, eligibility, claims and remittance."""
from pathlib import Path
from urllib.parse import urlencode

import httpx

from fastapi import Body, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from . import auth, billing, deid, ehr, hl7, x12

app = FastAPI(title="Healthcare Integration Toolkit")
STORE: dict[str, dict[str, dict]] = {r: {} for r in ("Patient", "Appointment", "Coverage", "Encounter")}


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
def search(resource: str = Depends(scoped)):
    entries = [{"resource": r} for r in STORE[resource].values()]
    return {"resourceType": "Bundle", "type": "searchset", "total": len(entries), "entry": entries}


@app.get("/fhir/{resource}/{rid}")
def read(rid: str, resource: str = Depends(scoped)):
    if rid not in STORE[resource]:
        raise HTTPException(404, "Not found")
    return STORE[resource][rid]


@app.post("/hl7")
def receive_hl7(message: str = Body(media_type="text/plain")):
    try:
        resources = hl7.to_fhir(message)
    except ValueError as error:
        raise HTTPException(400, str(error))
    for r in resources:
        # A scheduling message carries less demographics, so merge instead of replacing
        STORE[r["resourceType"]].setdefault(r["id"], {}).update({k: v for k, v in r.items() if v})
    return {"stored": [f"{r['resourceType']}/{r['id']}" for r in resources]}


@app.post("/eligibility/response")
def eligibility(edi: str = Body(media_type="text/plain")):
    return x12.parse_271(edi)


@app.post("/remittance")
def remittance(edi: str = Body(media_type="text/plain")):
    return [{**claim, "tasks": billing.triage(claim)} for claim in x12.parse_835(edi)]


@app.post("/redact")
def redact(text: str = Body(media_type="text/plain")):
    names = tuple(part for p in STORE["Patient"].values() for n in p.get("name", [])
                  for part in (n.get("family", ""), *n.get("given", [])))
    return {"text": deid.redact(text, names)}


ROOT = Path(__file__).parent
EXAMPLES = {"adt": "adt_a04.hl7", "siu": "siu_s12.hl7", "271": "271.edi", "835": "835.edi"}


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
    edi = x12.build_837p(c.claim_id, c.npi, c.payer, c.payer_id, c.last, c.first, c.member, c.dob, c.gender,
                         c.diagnosis, [(c.cpt, c.charge)])
    return {"edi": edi, "prior_authorization_required": billing.needs_prior_auth(c.cpt)}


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
    return [f"{r['resourceType']}/{r['id']}" for r in resources]


@app.get("/ehr/patients")
def ehr_patients(server: str = "open", name: str = ""):
    return ehr_call(ehr.search_patients, server, name)


@app.post("/ehr/import/{patient_id}")
def ehr_import(patient_id: str, server: str = "open"):
    return {"stored": store(ehr_call(ehr.fetch_record, server, patient_id))}


@app.get("/ehr/connect")
def ehr_connect(request: Request):
    return RedirectResponse(ehr_call(ehr.start_launch, str(request.url_for("ehr_callback"))), 302)


@app.get("/ehr/callback", name="ehr_callback")
def ehr_callback(code: str, state: str):
    patient = ehr_call(ehr.finish_launch, code, state)
    if patient:
        store(ehr_call(ehr.fetch_record, "smart", patient))
    return RedirectResponse(f"/?{urlencode({'connected': patient})}", 302)
