# Healthcare Integration Toolkit

Python and FastAPI service covering the path from a clinic message to a paid or appealed claim.

| Area | What it does |
|---|---|
| Web screen | Every step below from the browser |
| EHR connection | Patient search and record import over FHIR R4, open or with SMART on FHIR sign-in (SMART Health IT sandbox) |
| HL7 v2 | Reads ADT, SIU (scheduling) and ORU (lab result) messages and maps them to FHIR R4 |
| FHIR API | Read and search (by patient) for Patient, Appointment, Coverage, Encounter and Observation; CapabilityStatement and OperationOutcome errors |
| SMART on FHIR style OAuth 2.0 | Authorization code with PKCE and per-resource scopes |
| X12 eligibility | Builds 270 requests; reads benefits, remaining deductible and rejection reasons from 271 |
| X12 claims | Checks NPI and code formats, builds 837P claims, reads and balances 835 remittances |
| Billing workflow | Prior authorization tracking with claim hold, denial triage by CARC code, appeal drafts for human review |
| PHI | Redacts identifiers from text and Patient resources |
| Audit trail | Logs record access and intake without clinical content |

## Screenshots

![Signed in with SMART on FHIR](docs/screenshots/smart-sign-in.png)
![Patients from the EHR](docs/screenshots/patients.png)
![FHIR records](docs/screenshots/fhir-records.png)
![Eligibility](docs/screenshots/eligibility.png)
![Denial worklist](docs/screenshots/denials.png)

## Run

    pip install -r requirements.txt
    python -m pytest -q
    python workflow.py
    uvicorn app.main:app --reload    # open http://localhost:8000 (API docs at /docs)

## Deploy on Vercel

Import the repository at vercel.com/new and deploy with the default settings; Vercel finds `app/main.py`.
Records are held in memory, so they reset when the instance restarts and are visible to every visitor.

## Scope

- The EHR connection targets the SMART Health IT sandbox. A production EHR needs app registration with the
  vendor. The sign-in is kept in cookies, separate for each browser.
- Do not load real patient data: storage is in memory, `/hl7` and `/redact` are not authenticated, and
  authorization has no user login or consent screen.
- X12 support covers the core loops, not the full implementation guides or payer companion rules.
- Redaction covers common identifiers, not the whole HIPAA Safe Harbor list.
- The prior authorization code list is configured per payer.
