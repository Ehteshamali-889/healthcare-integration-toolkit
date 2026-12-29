"""ASC X12 5010: build 270 and 837P, read 271 and 835. Core loops only."""
from datetime import datetime


def _envelope(group: str, code: str, version: str, body: list[str]) -> str:
    now = datetime.now()
    isa = "*".join(["ISA", "00", " " * 10, "00", " " * 10, "ZZ", "CLINIC".ljust(15), "ZZ", "PAYER".ljust(15),
                    now.strftime("%y%m%d"), now.strftime("%H%M"), "^", "00501", "000000001", "0", "T", ":"])
    gs = f"GS*{group}*CLINIC*PAYER*{now:%Y%m%d}*{now:%H%M}*1*X*{version}"
    st = [f"ST*{code}*0001*{version}", *body]
    st.append(f"SE*{len(st) + 1}*0001")
    return "~".join([isa, gs, *st, "GE*1*1", "IEA*1*000000001"]) + "~"


def segments(edi: str) -> list[list[str]]:
    return [s.strip().split("*") for s in edi.split("~") if s.strip()]


def build_270(payer: str, payer_id: str, npi: str, last: str, first: str, member: str, dob: str) -> str:
    today = f"{datetime.now():%Y%m%d}"
    return _envelope("HS", "270", "005010X279A1", [
        f"BHT*0022*13*ELIG1*{today}*1200",
        "HL*1**20*1", f"NM1*PR*2*{payer}*****PI*{payer_id}",
        "HL*2*1*21*1", f"NM1*1P*2*CLINIC*****XX*{npi}",
        "HL*3*2*22*0", f"NM1*IL*1*{last}*{first}****MI*{member}",
        f"DMG*D8*{dob.replace('-', '')}", f"DTP*291*D8*{today}", "EQ*30",
    ])


REJECTIONS = {"71": "Date of birth does not match", "72": "Invalid or missing member ID",
              "73": "Invalid or missing name", "75": "Subscriber not found"}


def parse_271(edi: str) -> dict:
    result = {"active": False, "copay": None, "coinsurance_percent": None, "deductible": None,
              "deductible_remaining": None, "out_of_pocket_max": None, "errors": []}
    for s in segments(edi):
        if s[0] == "AAA" and len(s) > 3:
            result["errors"].append(REJECTIONS.get(s[3], f"Rejected with code {s[3]}"))
        if s[0] != "EB":
            continue
        s = s + [""] * (9 - len(s))
        code, period, amount = s[1], s[6], float(s[7]) if s[7] else None
        if code == "1":
            result["active"] = True
        elif code == "A" and s[8]:
            result["coinsurance_percent"] = round(float(s[8]) * 100, 2)
        elif code == "B":
            result["copay"] = amount
        elif code == "C":
            result["deductible_remaining" if period == "29" else "deductible"] = amount
        elif code == "G":
            result["out_of_pocket_max"] = amount
    return result


def build_837p(claim_id: str, npi: str, payer: str, payer_id: str, last: str, first: str, member: str,
               dob: str, gender: str, diagnosis: str, lines: list[tuple[str, float]],
               auth_number: str = "") -> str:
    today = f"{datetime.now():%Y%m%d}"
    total = sum(charge for _, charge in lines)
    body = [
        f"BHT*0019*00*{claim_id}*{today}*1200*CH",
        "NM1*41*2*CLINIC*****46*CLINIC", "PER*IC*BILLING*TE*5125550100", f"NM1*40*2*{payer}*****46*{payer_id}",
        "HL*1**20*1", f"NM1*85*2*CLINIC*****XX*{npi}", "N3*100 MAIN ST", "N4*AUSTIN*TX*787010000",
        "REF*EI*123456789",
        "HL*2*1*22*0", "SBR*P*18*******CI", f"NM1*IL*1*{last}*{first}****MI*{member}",
        "N3*12 OAK STREET", "N4*AUSTIN*TX*78701", f"DMG*D8*{dob.replace('-', '')}*{gender}",
        f"NM1*PR*2*{payer}*****PI*{payer_id}",
        f"CLM*{claim_id}*{total:g}***11:B:1*Y*A*Y*Y",
        *([f"REF*G1*{auth_number}"] if auth_number else []), f"HI*ABK:{diagnosis.replace('.', '')}",
    ]
    for number, (cpt, charge) in enumerate(lines, 1):
        body += [f"LX*{number}", f"SV1*HC:{cpt}*{charge:g}*UN*1***1", f"DTP*472*D8*{today}"]
    return _envelope("HC", "837", "005010X222A1", body)


def parse_835(edi: str) -> list[dict]:
    claims: list[dict] = []
    for s in segments(edi):
        if s[0] == "CLP":
            claims.append({"claim_id": s[1], "status": s[2], "charged": float(s[3]), "paid": float(s[4]),
                           "adjustments": []})
        elif s[0] == "CAS" and claims:
            # CAS repeats in triples: reason code, amount, quantity
            for i in range(2, len(s), 3):
                if s[i]:
                    claims[-1]["adjustments"].append({"group": s[1], "reason": s[i], "amount": float(s[i + 1])})
    return claims
