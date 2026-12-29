"""PHI redaction for free text and Patient resources (part of the HIPAA Safe Harbor identifiers)."""
import copy
import re

PATTERNS = [
    ("EMAIL", r"[\w.+-]+@[\w-]+\.[\w.]+"),
    ("URL", r"https?://\S+"),
    ("IP", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ("MEMBER_ID", r"\b(?:member|policy|account)(?: id| number| no\.?)?[ :#]+[A-Z]*\d[A-Z0-9-]*"),
    ("SSN", r"\b\d{3}-\d{2}-\d{4}\b"),
    ("PHONE", r"(?:\(\d{3}\)|\b\d{3})[ .-]?\d{3}[ .-]?\d{4}\b"),
    ("MRN", r"\bMRN[ :#]*\w+\b"),
    ("DATE", r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})\b"),
]


def redact(text: str, known_names: tuple[str, ...] = ()) -> str:
    for label, pattern in PATTERNS:
        text = re.sub(pattern, f"[{label}]", text, flags=re.IGNORECASE)
    for name in filter(None, known_names):
        text = re.sub(rf"\b{re.escape(name)}\b", "[NAME]", text, flags=re.IGNORECASE)
    return text


def deidentify_patient(patient: dict) -> dict:
    out = copy.deepcopy(patient)
    for key in ("name", "telecom", "identifier", "id"):
        out.pop(key, None)
    if out.get("birthDate"):
        out["birthDate"] = out["birthDate"][:4]
    if out.get("address"):
        out["address"] = [{"state": a.get("state", "")} for a in out["address"]]
    return out
