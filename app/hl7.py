"""HL7 v2 (ADT, SIU, ORU) parsing and mapping to FHIR R4 resources."""


def parse(message: str) -> dict[str, list[list[str]]]:
    segments: dict[str, list[list[str]]] = {}
    for line in message.replace("\r", "\n").split("\n"):
        if line.strip():
            fields = line.strip().split("|")
            if fields[0] == "MSH":
                fields.insert(1, "|")  # MSH-1 is the separator itself
            segments.setdefault(fields[0], []).append(fields)
    if "MSH" not in segments:
        raise ValueError("Not an HL7 v2 message: MSH segment missing")
    return segments


def field(segments, name: str, index: int, component: int = 0) -> str:
    try:
        return segments[name][0][index].split("^")[component]
    except (KeyError, IndexError):
        return ""


def _date(value: str) -> str:
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) >= 8 else ""


def _instant(value: str) -> str:
    return f"{_date(value)}T{value[8:10]}:{value[10:12]}:00Z" if len(value) >= 12 else ""


def _observations(segments, mrn: str, ref: dict) -> list[dict]:
    """One FHIR Observation per OBX result."""
    order = field(segments, "OBR", 3) or field(segments, "OBR", 2) or "result"
    observations = []
    for number, obx in enumerate(segments.get("OBX", []), 1):
        obx += [""] * (12 - len(obx))
        code, display = (obx[3].split("^") + [""])[:2]
        item = {"resourceType": "Observation", "id": f"{mrn}-{order}-{number}", "subject": ref,
                "status": {"F": "final", "C": "amended"}.get(obx[11], "preliminary"),
                "code": {"coding": [{"code": code, "display": display}]},
                "effectiveDateTime": _instant(field(segments, "OBR", 7))}
        unit = obx[6].split("^")[0]
        try:
            item["valueQuantity"] = {"value": float(obx[5]), "unit": unit}
        except ValueError:
            item["valueString"] = obx[5]
        if obx[7]:
            item["referenceRange"] = [{"text": obx[7]}]
        if obx[8]:
            item["interpretation"] = [{"coding": [{"code": obx[8]}]}]
        observations.append(item)
    return observations


def to_fhir(message: str) -> list[dict]:
    seg = parse(message)
    kind, event = field(seg, "MSH", 9), field(seg, "MSH", 9, 1)
    mrn = field(seg, "PID", 3)
    if not mrn:
        raise ValueError("PID-3 patient identifier is required")
    patient = {
        "resourceType": "Patient", "id": mrn,
        "identifier": [{"system": "urn:mrn", "value": mrn}],
        "name": [{"family": field(seg, "PID", 5), "given": [field(seg, "PID", 5, 1)]}],
        "birthDate": _date(field(seg, "PID", 7)),
        "gender": {"F": "female", "M": "male"}.get(field(seg, "PID", 8), "unknown"),
    }
    if field(seg, "PID", 11):
        patient["address"] = [{"line": [field(seg, "PID", 11)], "city": field(seg, "PID", 11, 2),
                               "state": field(seg, "PID", 11, 3), "postalCode": field(seg, "PID", 11, 4)}]
    if field(seg, "PID", 13):
        patient["telecom"] = [{"system": "phone", "value": field(seg, "PID", 13)}]
    resources = [patient]
    ref = {"reference": f"Patient/{mrn}"}
    if kind == "ADT":
        visit = field(seg, "PV1", 19) or f"{mrn}-visit"
        resources.append({"resourceType": "Encounter", "id": visit, "status": "in-progress",
                          "class": {"code": "AMB"}, "subject": ref})
        if "IN1" in seg:
            resources.append({"resourceType": "Coverage", "id": f"{mrn}-cov", "status": "active",
                              "beneficiary": ref, "subscriberId": field(seg, "IN1", 36),
                              "payor": [{"display": field(seg, "IN1", 4)}]})
    elif kind == "SIU":
        status = {"S12": "booked", "S13": "booked", "S14": "booked", "S15": "cancelled"}.get(event, "proposed")
        resources.append({"resourceType": "Appointment", "id": field(seg, "SCH", 1), "status": status,
                          "description": field(seg, "SCH", 7),
                          "start": _instant(field(seg, "SCH", 11, 3)), "end": _instant(field(seg, "SCH", 11, 4)),
                          "participant": [{"actor": ref, "status": "accepted"}]})
    elif kind == "ORU":
        resources += _observations(seg, mrn, ref)
    else:
        raise ValueError(f"Unsupported message type: {kind}")
    return resources
