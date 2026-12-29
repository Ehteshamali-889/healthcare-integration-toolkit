"""End to end: HL7 intake, eligibility, prior auth, claim, remittance, appeal, redaction."""
from pathlib import Path

from app import billing, deid, hl7, x12

data = Path(__file__).parent / "data"
patient, _, coverage = hl7.to_fhir((data / "adt_a04.hl7").read_text())
appointment = hl7.to_fhir((data / "siu_s12.hl7").read_text())[1]
name = patient["name"][0]
print("Appointment:", appointment["start"], appointment["description"])

person = ("Acme Health", "60054", "1234567893", name["family"], name["given"][0], coverage["subscriberId"],
          patient["birthDate"])
print("\n270:", x12.build_270(*person))
print("\n271:", x12.parse_271((data / "271.edi").read_text()))
print("\nMRI 70553 needs prior authorization:", billing.needs_prior_auth("70553"))
print("\n837P:", x12.build_837p("CLM100", "1234567893", "Acme Health", "60054", name["family"],
                                name["given"][0], coverage["subscriberId"], patient["birthDate"], "F",
                                "J06.9", [("99213", 150)]))
for claim in x12.parse_835((data / "835.edi").read_text()):
    for task in billing.triage(claim):
        print("\nTask:", task)
        if task["action"] == "appeal":
            print(billing.appeal_letter(task, "Acme Health"))
note = "Jane Carter (MRN1001), DOB 04/12/1985, phone (512)555-0142 asked to reschedule."
print("Redacted:", deid.redact(note, (name["family"], name["given"][0])))
print("De-identified:", deid.deidentify_patient(patient))
