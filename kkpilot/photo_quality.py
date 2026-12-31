"""Source-bound second look for the staging KK workflow.

The extraction and the application are never rewritten. Evidence is provided by
the local reader, not by the applicant, and must be for the same image and row.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re

from nik_router.routing import birth, digits, namekey


def identity_hash(doc):
    value = json.dumps([doc["household"], doc["members"]], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _exact_cell(cell, key):
    if not cell or cell.get("stable") is not True or cell.get("match") != [True, True]:
        return False
    if len(cell["confidence"]) != 2 or not all(.90 <= x <= 1 for x in cell["confidence"]):
        return False
    if key != "name" and (len(cell["weakest_digit"]) != 2
                          or not all(.90 <= x <= 1 for x in cell["weakest_digit"])):
        return False
    return 0 <= cell["signal"]["row_offset"] <= .35


def _same_person(reader, target):
    found = [m for m in reader["members"] if m["row_number"] == target["row_number"]]
    if len(found) != 1:
        return False
    row = found[0]
    return (namekey(row.get("full_name")) == namekey(target.get("full_name"))
            and digits(row.get("nik_raw")) == digits(target.get("nik_raw"))
            and birth(row.get("birth_date_raw")) == birth(target.get("birth_date_raw")))


def corroborates(doc, flag, signals):
    """Only resolve missing OCR ownership, never a conflicting value or an existing decision."""
    n = flag["row"]
    if not signals or not signals.get("source") or signals.get("identity") != identity_hash(doc) or signals.get("row") != n:
        return False
    if (not signals.get("bound") or signals.get("protected") or flag["structural"]
            or flag["row_binding"] != "unverified" or flag.get("birth_evidence") == "conflict"
            or not set(flag["reasons"]) <= {"no_unique_row_anchor", "no_unique_clear_ocr"}):
        return False
    if doc.get("layout_family") != "modern" or not signals.get("readers_agree"):
        return False
    if not all(_exact_cell(signals["cells"].get(k), k) for k in ("ord","name","nik","dob")):
        return False
    # Independent DU tokens must be on the same line in the same source frame.
    du = signals.get("du") or {}
    dates = du.get("dob") or []
    return (du.get("du_id_count") == 1 and du.get("idmatch") is True
            and .90 <= du.get("du_id_quality",0) <= 1
            and du.get("name") is True and .90 <= du.get("minimum",0) <= 1
            and len(dates)==1 and dates[0][0] is True and .90 <= dates[0][1] <= 1)


def bind_evidence(doc, primary, hybrid, row, source, cells, du, date_edge, *, registered, protected=False):
    """Bind observations to an exact roster. A changed document invalidates the proof."""
    if not registered or not re.fullmatch("[a-f0-9]{64}",source or ""):
        return None
    values = [item for item in cells.values() if item]
    if not values or any(item["signal"].get("source") != source for item in values):
        return None
    rows = doc["members"]
    if [m["row_number"] for m in rows] != list(range(1,len(rows)+1)) or not 1 <= row <= len(rows):
        return None
    target=rows[row-1]
    names = Counter("".join(namekey(m.get("full_name")).split()) for m in rows)
    ids = Counter(digits(m.get("nik_raw")) for m in rows)
    name = "".join(namekey(target.get("full_name")).split())
    nik = digits(target.get("nik_raw"))
    clear = bool(name and names[name]==1 and nik and ids[nik]==1 and birth(target.get("birth_date_raw")))
    return dict(row=row,identity=identity_hash(doc),source=source,cells=cells,du=du,
                date_edge=date_edge,protected=protected,bound=True,
                readers_agree=clear and _same_person(primary,target) and _same_person(hybrid,target))


def refine_flags(doc, flags, observations, *, source_hash):
    result=[]
    for raw in flags:
        flag=dict(raw)
        evidence = observations.get(flag["row"])
        if evidence and source_hash and evidence.get("source") == source_hash and corroborates(doc,flag,evidence):
            flag.update(row_binding="confirmed",printed_ordinal=flag["row"],birth_evidence="confirmed",
                        primary=False,strict=False,reasons=[],binding_method="focused_row_and_du")
        result.append(flag)
    return result


def _unreliable_date(cell):
    if not cell or cell.get("match")==[True,True]:
        return False
    return cell.get("different") or not cell.get("stable")


def action(result, flag, signals, layout):
    """Triage is advisory. Conflicts can hold a result; photo quality can never release one."""
    row=result.get("member_row")
    if result["status"] == "checking":
        return "checking", "routing", []
    if result["status"] == "resubmit":
        return "retake", "operator_unreadable", ["nik"]
    if not flag or not row:
        return "review", "identify_member", ["name","nik"]
    cells=(signals or {}).get("cells",{})
    dob=cells.get("dob")
    person=cells.get("name")
    nik=cells.get("nik")
    if "birth_conflict" in flag.get("reasons",[]):
        return "review", "printed_inconsistency", ["nik","dob"]
    if result["status"]=="ready" and signals and (
            not dob or not person or (not nik and not signals.get("nik_reviewed")) or any(c and c.get("unread") == 2 for c in (person,nik,dob))):
        return "review", "missing_cell_evidence", ["name","dob"]
    if (result["status"]=="ready" and not _unreliable_date(dob)
            and not any(c and c["different"] for c in (person,nik))):
        return "ready", "verified", []
    # Softness and size are indicators for requesting a clearer photo only
    # when local reads also fail. Thresholds are staging heuristics.
    if dob and _unreliable_date(dob):
        signal=dob["signal"]
        edge=(signals or {}).get("date_edge") or {}
        if (signal["size"][0] <= 52 and signal["ink_h"] <= 6.5
                and min(dob["weakest_digit"]) < .75):
            return "retake", "tiny_date", ["name","dob"]
        if (edge.get("strength",1)<.30 and max(dob["confidence"])<.90
                and min(dob["weakest_digit"])<.70):
            return "retake", "soft_date", ["dob"]
        if (person and max(person["confidence"])<.70 and not person["stable"]
                and not dob["stable"] and result["kk_header_evidence"]=="unverified"):
            return "retake", "weak_header_and_row", ["header","name","dob"]
    if result.get("kk_header_evidence") in {"conflict","unverified"}:
        return "review", "header_check", ["header"]
    if layout=="legacy" and nik and nik["different"]:
        return "review", "nik_disagreement", ["nik"]
    if dob and dob["unread"] == 2 and person and person["different"]:
        return "review", "invalid_month_or_date", ["name","dob"]
    if _unreliable_date(dob) or flag.get("birth_evidence")=="conflict":
        return "review", "date_disagreement", ["dob","name"] if person and person["different"] else ["dob"]
    if person and person["different"]:
        return "review", "name_disagreement", ["name","ord"]
    if nik and nik["different"]:
        return "review", "nik_disagreement", ["nik"]
    if any(f["state"]=="different" for f in result["fields"]):
        return "review", "application_disagreement", [f["key"] for f in result["fields"] if f["state"]=="different"]
    return "review", "check_row", ["name","nik"]


COPY = {
    "missing_cell_evidence": "Open the applicant row and check the unreadable cells.",
    "invalid_month_or_date": "Check the spelling and birth date against the original row.",
    "tiny_date": "Request a closer photo showing the name and birth date on one row.",
    "soft_date": "Request a sharper photo showing the row number, name and birth date.",
    "weak_header_and_row": "Request the top of the card and the full applicant row.",
    "header_check": "Compare the entire printed family card number, including leading zeros.",
    "printed_inconsistency": "Compare the printed NIK and birth date with supporting identity documents.",
    "name_disagreement": "Check the spelling and row number on the original card.",
    "nik_disagreement": "The NIK readings differ. Check each digit in the applicant row.",
    "date_disagreement": "Check the printed birth date in the applicant row.",
}


def apply_action(result, flag, signals, layout):
    choice,code,fields=action(result,flag,signals,layout)
    if result["status"]=="ready" and choice!="ready":
        result["status"]="review"
    result.update(next_step=choice,quality_code=code,focus_fields=fields)
    if code in COPY:
        result["reason"]=COPY[code]
    return result
