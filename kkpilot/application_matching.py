"""Pure comparison of a financing application with one KK snapshot and its review events."""
from __future__ import annotations

from copy import deepcopy
from .applicant_checks import describe
from .printed_evidence import bound_header, number_key, supports_birth
from .photo_quality import apply_action, identity_hash, refine_flags
import re
import unicodedata

from nik_router.routing import birth, box, classify, digits, namekey

FIELDS = {
    "full_name": "Applicant name",
    "nik_raw": "NIK",
    "birth_date_raw": "Date of birth",
    "kk_number_raw": "Family card number",
    "relationship_to_head": "Family relationship",
}


def identifier_digits(key, raw, layout):
    """Compare the complete printed value, preserving zeros and field boundaries."""
    if key not in ("nik_raw", "kk_number_raw") or not isinstance(raw, str) or len(raw)>80:
        return None
    text = raw.strip(" ")
    is_kk = key == "kk_number_raw"
    if "/" in text:
        # Older registry numbers use slash-delimited groups. Restrict this
        # convention to the two header shapes observed in the pilot.
        if layout != "legacy" or not is_kk:
            return None
        if not re.fullmatch(r"[0-9]{6}/(?:[0-9]{4}/)?[0-9]{2}/[0-9]{5}", text):
            return None
        return text.replace("/", "")
    if not re.fullmatch(r"[0-9]+(?:(?: +| *[.-] *)[0-9]+)*",text):
        return None
    value = re.sub(r"[ .-]", "", text)
    if len(value)==16:
        return value
    if layout=="legacy" and (len(value)==13 or (is_kk and len(value)==17)):
        return value
    return None


def compare_identifier(key, application_value, document_value, layout):
    supplied = identifier_digits(key, application_value, layout)
    printed = identifier_digits(key, document_value, layout)
    if supplied is None or printed is None:
        return "unverified"
    return "match" if supplied == printed else "different"


def field_comparison(key, supplied, printed, layout):
    if key in ("nik_raw", "kk_number_raw"):
        return compare_identifier(key, supplied, printed, layout)
    left, right = normalized(key, supplied), normalized(key, printed)
    if left is None or right is None:
        return "unverified"
    return "match" if left == right else "different"


def header_evidence(document, ocr):
    """For a legacy width, verify an explicit KK heading above the member table."""
    layout = document.get("layout_family")
    value = identifier_digits("kk_number_raw", document["household"].get("kk_number_raw"), layout)
    if value is None:
        return "unverified"
    standard = len(value)==16
    lines = [(text, confidence, box(polygon)) for text, confidence, polygon in
             zip(ocr.get("rec_texts",[]),ocr.get("rec_scores",[]),ocr.get("rec_polys") or [])]
    nik_values = {identifier_digits("nik_raw",m.get("nik_raw"),layout) for m in document["members"]} - {None}
    top = min((bounds[1] for text,score,bounds in lines if bounds and
               identifier_digits("nik_raw",text,layout) in nik_values), default=None)
    if top is None:
        return "standard" if standard else "unverified"
    headers = []
    for text, score, bounds in lines:
        if not bounds or bounds[3]>=top or not isinstance(text,str):
            continue
        label = re.fullmatch(r"(?:NO(?:MOR)?(?: +KK)?[. :]+)([0-9][0-9 .\-/]*)", text.strip(" "), re.I)
        if label:
            headers.append((identifier_digits("kk_number_raw",label[1],layout),score))
    if standard:
        strong = {v for v, conf in headers if v and len(v)==16 and .90 <= conf <= 1}
        return "conflict" if strong - {value} else "standard"
    if len(headers)!=1 or not .90 <= headers[0][1] <= 1 or not headers[0][0]:
        return "unverified"
    return "confirmed" if headers[0][0]==value else "conflict"


def normalized(key, value):
    if not isinstance(value, str) or not value.strip():
        return None
    if key in {"nik_raw", "kk_number_raw"}:
        return digits(value)
    if key == "birth_date_raw":
        return birth(value)
    return namekey(unicodedata.normalize("NFC", value))


def locate(application, rows, outcomes, layout=None):
    """Use an unambiguous name for comparison, never transfer a NIK to resolve a tie."""
    name = normalized("full_name", application.get("full_name"))
    number = identifier_digits("nik_raw", application.get("nik_raw"), layout)
    by_name = [m for m in rows if name and normalized("full_name", m["full_name"]) == name]
    by_id = [m for m in rows if number and identifier_digits("nik_raw",
             outcomes.get(m["row_number"], {}).get("effective_nik"), layout) == number]
    if len(by_name) == 1:
        return by_name[0]
    if not by_name and len(by_id) == 1:
        return by_id[0]
    return None


def match_application(application, extraction, review, ocr, angle=0, *, focused=None, source_hash=None):
    """Only a fully bound, reconciled result may populate a downstream record."""
    rows = extraction["members"]
    outcomes = {item["row_number"]: item for item in review.get("members", [])}
    by_number = {m["row_number"]: m for m in rows}
    layout = extraction.get("layout_family")
    observations = {}
    if focused and source_hash:
        observations = {row: obs for row,obs in focused.items()
                        if obs and obs.get("bound") and obs.get("source")==source_hash and obs.get("row")==row
                        and obs.get("identity")==identity_hash(extraction)}

    header = header_evidence(extraction, ocr)
    boxed = bound_header(observations, extraction, source_hash) if layout == "legacy" else None
    if boxed:
        header = "confirmed"
    date_source = "page"
    member = locate(application, rows, outcomes, layout)
    number = member["row_number"] if member else None
    outcome = outcomes.get(number, {})
    fields = []
    for key, label in FIELDS.items():
        original = (extraction["household"] if key == "kk_number_raw" else member or {}).get(key)
        effective = outcome.get("effective_nik") if key == "nik_raw" else original
        input_state = field_comparison(key, application.get(key), original, layout)
        state = field_comparison(key, application.get(key), effective, layout)
        if key == "kk_number_raw" and boxed:
            effective = boxed
            supplied = number_key(application.get(key))
            if supplied:
                input_state = state = "match" if supplied == number_key(boxed) else "different"
            else:
                input_state = state = "unverified"
        if key == "nik_raw" and outcome.get("status") == "awaiting_review":
            state = "pending"
        fields.append(dict(key=key, label=label, original=original, effective=effective,
                           application=application.get(key), state=state, input_state=input_state))

    # Approval of the applicant never authorizes another member's fields.
    household_status = "checking"
    blockers = []
    optical_date = "unverified"
    flag = None
    def make_result(status, reason):
        response = dict(status=status, reason=reason, member_row=number, fields=fields,
                    household_status=household_status, household_review_rows=blockers,
                    applicant_birth_evidence=optical_date, kk_header_evidence=header,
                    boxed_header_verified=bool(boxed), applicant_birth_source=date_source,
                    input_fields_match=all(field["input_state"]=="match" for field in fields))
        if flag is None or status == "checking":
            return apply_action(response, flag, None, layout)
        evidence = observations.get(number)
        # A reviewed digit supersedes only that digit. It must not erase
        # contradictory observations for other fields on the original image.
        if focused is not None and status=="ready" and not evidence:
            return apply_action({**response, "status":"review", "reason":"The image does not clearly show this row."},flag,None,layout)
        if evidence and outcome.get("status") in {"confirmed_as_printed","corrected_by_reviewer"}:
            evidence = {**evidence, "nik_reviewed":True, "cells":{k:v for k,v in evidence["cells"].items() if k!="nik"}}
        return apply_action(response, flag, evidence, layout)

    def result(status, reason):
        decision=make_result(status,reason)
        return describe(decision,flag,observations.get(number),member,outcome,layout)

    if not review.get("routing_complete"):
        return result("checking", "Member checks are still in progress.")
    household_status = "review"
    if (not review.get("member_mapping_complete") or len(by_number) != len(rows)
            or len(outcomes) != len(rows) or by_number.keys() != outcomes.keys()
            or set(by_number) != set(range(1, len(rows) + 1))):
        return result("review", "Check which row belongs to each member.")

    # Preserve the original NIK of an open case while checking collisions.
    # Dropping the pending row would let a partially corrected swap pass.
    reconciled = deepcopy(extraction)
    closed = {"stored_without_case", "corrected_by_reviewer", "confirmed_as_printed"}
    for row in reconciled["members"]:
        state = outcomes[row["row_number"]]
        if state["status"] in closed:
            row["nik_raw"] = state["effective_nik"]
    fresh = classify(reconciled, reconciled, reconciled, ocr, angle)
    checks = {f["row"]: f for f in refine_flags(reconciled, fresh, observations, source_hash=source_hash)}
    blockers = sorted(n for n, info in outcomes.items()
                      if info["status"] not in closed
                      or checks[n]["row_binding"] != "confirmed" or checks[n]["structural"])
    if any(item["status"] == "needs_clearer_photo" for item in outcomes.values()):
        household_status = "resubmit"
    elif not blockers:
        household_status = "ready"

    if not member:
        return result("review", "Check the applicant name and NIK on the card.")
    flag = checks[number]
    optical_date = flag.get("birth_evidence", "unverified")
    evidence = observations.get(number)
    joined = ((evidence or {}).get("du") or {}).get("joined_birth")
    if joined == "conflict":
        optical_date = "conflict"
    elif (optical_date == "unverified" and flag.get("row_binding") == "confirmed"
          and outcome.get("status") in {"stored_without_case", "confirmed_as_printed"}
          and outcome.get("effective_nik") == member.get("nik_raw")
          and flag.get("printed_ordinal") == number and supports_birth(evidence)):
        optical_date = "confirmed"
        date_source = "bound_date_words"
    if outcome["status"] == "needs_clearer_photo":
        return result("resubmit", "Request a clearer photo of the whole applicant row.")
    if optical_date == "conflict":
        return result("review", f"Check the conflicting birth date in row {number}.")
    if outcome["status"] == "awaiting_review":
        return result("review", f"Compare the name and NIK with row {number}.")
    if number in blockers:
        return result("review", f"The NIK is not uniquely tied to row {number}.")
    differences = [field["label"] for field in fields if field["state"] == "different"]
    if differences:
        return result("review", ", ".join(differences) + " differs. Compare the form with the card.")
    if any(field["state"] != "match" for field in fields):
        return result("review", "Complete the missing fields and check the original card.")
    if header not in {"standard", "confirmed"}:
        return result("review", "Check the number at the top of the card.")
    if flag.get("printed_ordinal") != number:
        return result("review", f"Check the printed number for row {number}.")
    if optical_date != "confirmed":
        return result("review", f"Verify the birth date on row {number}.")
    return result("ready", f"All five fields match the applicant on row {number}.")
