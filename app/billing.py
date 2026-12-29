"""Prior authorization checks, denial triage from remittance data and appeal drafting."""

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
