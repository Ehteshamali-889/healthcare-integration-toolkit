from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient

from app import auth, billing, deid, ehr, hl7, x12
from app.main import app

data = Path(__file__).parent.parent / "data"
client = TestClient(app)
TEXT = {"Content-Type": "text/plain"}


def get_token(scope):
    verifier = "v" * 50
    r = client.get("/auth/authorize", params={
        "client_id": "front-desk-app", "redirect_uri": "http://localhost:9000/callback", "scope": scope,
        "state": "xyz", "code_challenge": auth.s256(verifier)}, follow_redirects=False)
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    body = {"code": code, "client_id": "front-desk-app", "code_verifier": verifier}
    token = client.post("/auth/token", data=body).json()["access_token"]
    assert client.post("/auth/token", data=body).status_code == 400  # code is single use
    return {"Authorization": f"Bearer {token}"}


def test_hl7_to_fhir_and_scopes():
    for name in ("adt_a04.hl7", "siu_s12.hl7"):
        assert client.post("/hl7", content=(data / name).read_text(), headers=TEXT).status_code == 200
    assert client.get("/fhir/Patient/MRN1001").status_code == 401
    headers = get_token("user/Patient.read")
    patient = client.get("/fhir/Patient/MRN1001", headers=headers).json()
    assert patient["name"][0]["family"] == "Carter" and patient["address"]
    assert client.get("/fhir/Appointment", headers=headers).status_code == 401
    bundle = client.get("/fhir/Appointment", headers=get_token("user/*.read")).json()
    assert bundle["entry"][0]["resource"]["start"] == "2027-01-05T09:00:00Z"


def test_coverage_and_appointment_fields():
    coverage = hl7.to_fhir((data / "adt_a04.hl7").read_text())[2]
    assert coverage["subscriberId"] == "W123456789" and coverage["payor"][0]["display"] == "Acme Health"
    appointment = hl7.to_fhir((data / "siu_s12.hl7").read_text())[1]
    assert appointment["description"] == "Follow-up visit"


def test_bad_hl7_is_rejected():
    assert client.post("/hl7", content="hello", headers=TEXT).status_code == 400
    assert hl7.parse((data / "adt_a04.hl7").read_text())["MSH"][0][9] == "ADT^A04"


def test_eligibility():
    edi = x12.build_270("Acme", "1", "1234567893", "Carter", "Jane", "W1", "1985-04-12")
    parts = x12.segments(edi)
    assert len(edi.split("~")[0]) == 105  # ISA is fixed width
    st = next(i for i, s in enumerate(parts) if s[0] == "ST")
    se = next(i for i, s in enumerate(parts) if s[0] == "SE")
    assert int(parts[se][1]) == se - st + 1
    assert x12.parse_271((data / "271.edi").read_text()) == {"active": True, "copay": 25.0, "deductible": 500.0}


def test_claim_and_remittance():
    edi = x12.build_837p("C1", "1", "Acme", "1", "Carter", "Jane", "W1", "1985-04-12", "F", "J06.9",
                         [("99213", 150), ("87880", 30)])
    assert "CLM*C1*180***11:B:1" in edi and "HI*ABK:J069" in edi
    paid, denied = x12.parse_835((data / "835.edi").read_text())
    assert [t["action"] for t in billing.triage(paid)] == ["write_off", "bill_patient"]
    assert billing.triage(denied)[0]["action"] == "appeal"
    assert billing.needs_prior_auth("72148") and not billing.needs_prior_auth("99213")


def test_redaction():
    out = deid.redact("Jane, 512-555-0142, a@b.com, 123-45-6789, 2026-01-02", ("Jane",))
    assert out == "[NAME], [PHONE], [EMAIL], [SSN], [DATE]"
    patient = hl7.to_fhir((data / "adt_a04.hl7").read_text())[0]
    safe = deid.deidentify_patient(patient)
    assert safe["birthDate"] == "1985" and "name" not in safe and safe["address"] == [{"state": "TX"}]


def fake_ehr(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("smart-configuration"):
        return httpx.Response(200, json={"authorization_endpoint": "https://ehr.test/authorize",
                                         "token_endpoint": "https://ehr.test/token"})
    if path == "/token":
        return httpx.Response(200, json={"access_token": "t1", "patient": "p1"})
    if path.endswith("/Patient/p1"):
        return httpx.Response(200, json={"resourceType": "Patient", "id": "p1", "name": [{"family": "Stone"}]})
    if path.endswith("/Encounter"):
        return httpx.Response(200, json={"entry": [{"resource": {"resourceType": "Encounter", "id": "e1"}}]})
    return httpx.Response(403)


def test_ehr_import_and_smart_launch(monkeypatch):
    monkeypatch.setattr(ehr, "transport", httpx.MockTransport(fake_ehr))
    stored = client.post("/ehr/import/p1").json()["stored"]
    assert stored == ["Patient/p1", "Encounter/e1"]
    assert client.get("/ehr/patients", params={"server": "other"}).status_code == 400
    assert client.post("/ehr/import/p1", params={"server": "smart"}).status_code == 401
    r = client.get("/ehr/connect", follow_redirects=False)
    query = parse_qs(urlparse(r.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"] and query["aud"] == [ehr.SERVERS["smart"]]
    done = client.get("/ehr/callback", params={"code": "c", "state": query["state"][0]}, follow_redirects=False)
    assert done.headers["location"] == "/?connected=p1"
    assert client.get("/ehr/callback", params={"code": "c", "state": query["state"][0]}).status_code == 400


def test_ui_endpoints():
    assert "Healthcare Integration Toolkit" in client.get("/").text
    assert client.get("/examples/adt").text.startswith("MSH")
    assert client.get("/examples/nope").status_code == 404
