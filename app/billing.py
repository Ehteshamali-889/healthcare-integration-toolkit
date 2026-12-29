"""Prior authorization checks, denial triage from remittance data and appeal drafting."""

import re

PRIOR_AUTH_CPT = {"70553", "72148", "27447"}  # example payer rule list; set per payer contract

ACTIONS = {  # CARC code: (meaning, next step)
    "1": ("Deductible", "bill_patient"),
    "2": ("Coinsurance", "bill_patient"),
    "3": ("Copayment", "bill_patient"),
    "45": ("Charge exceeds fee schedule", "write_off"),
    "16": ("Missing or invalid information", "correct_and_resubmit"),
    "18": ("Duplicate claim", "review"),
    "27": ("Coverage terminated", "verify_eligibility"),
    "29": ("Filing limit expired", "appeal"),
    "50": ("Not medically necessary", "appeal"),
    "97": ("Bundled into another service", "review"),
    "197": ("Prior authorization absent", "appeal"),
}


def needs_prior_auth(cpt: str) -> bool:
    return cpt in PRIOR_AUTH_CPT


def valid_npi(npi: str) -> bool:
    """10 digits with a Luhn check digit over the 80840 prefix."""
    if not (len(npi) == 10 and npi.isdigit()):
        return False
    total = 0
    for place, char in enumerate(reversed("80840" + npi)):
        digit = int(char) * (2 if place % 2 else 1)
        total += digit - 9 if digit > 9 else digit
    return total % 10 == 0


def validate_claim(npi: str, diagnosis: str, cpt: str, charge: float) -> list[str]:
    """Catches the errors a clearinghouse would reject before the claim leaves."""
    checks = [(valid_npi(npi), "Provider NPI is not valid"),
              (re.fullmatch(r"[A-TV-Z]\d[0-9A-Z](\.?[0-9A-Z]{1,4})?", diagnosis), "ICD-10 code format is not valid"),
              (re.fullmatch(r"\d{4}[0-9A-Z]", cpt), "CPT or HCPCS code format is not valid"),
              (charge > 0, "Charge must be above zero")]
    return [message for passed, message in checks if not passed]


def balanced(claim: dict) -> bool:
    """835 rule: charge minus adjustments equals payment."""
    adjusted = sum(a["amount"] for a in claim["adjustments"])
    return abs(claim["charged"] - adjusted - claim["paid"]) < 0.005


def triage(claim: dict) -> list[dict]:
    """Anything with an unknown code goes to a person."""
    tasks = []
    for adj in claim["adjustments"]:
        meaning, action = ACTIONS.get(adj["reason"], ("Unrecognised reason code", "review"))
        tasks.append({"claim_id": claim["claim_id"], "code": f"{adj['group']}-{adj['reason']}",
                      "amount": adj["amount"], "meaning": meaning, "action": action})
    return tasks


def appeal_letter(task: dict, payer: str) -> str:
    return (f"To: {payer} Appeals Department\n"
            f"Re: Claim {task['claim_id']}, adjustment {task['code']} ({task['meaning']}), "
            f"amount ${task['amount']:.2f}\n\n"
            "We request reconsideration of this claim. Supporting clinical documentation is enclosed.\n\n"
            "DRAFT: a billing specialist must review this before it is sent.\n")
