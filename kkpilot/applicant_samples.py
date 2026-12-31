"""Fictional source documents and reader observations for the portable exercise.

All NIKs have a reserved-looking zero prefix to distinguish the examples from
real cards. The printed row, captured fields, application and KTP are separate
objects. Mutations are injected here, never into the decision engine.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
from html import escape

from .application_matching import match_application
from .member_outcomes import member_nik_outcomes
from .three_sources import IDENTITY, KEYS, fingerprint, scan_card
from .validation import HOUSEHOLD_FIELDS, MEMBER_FIELDS, assert_valid_payload
from nik_router.routing import classify

BATCH = "PRACTICE"
SAMPLES = ("ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHO", "FOXTROT",
           "GOLF", "HOTEL", "INDIA", "JULIET", "KILO", "LIMA")


def identity_image(card: dict) -> bytes:
    """Render a fictional text slip, never a government ID or a source scan."""
    values = [card.get(k) or "Not available" for k in IDENTITY]
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="400" viewBox="0 0 1000 400">',
        '<rect width="100%" height="100%" fill="#eef6fb"/>',
        '<g font-family="sans-serif" fill="#163856">',
        '<text x="36" y="60" font-size="32" font-weight="bold">KTP exercise · fictional data</text>',
    ]
    for i, (key, val) in enumerate(zip(("NIK", "Name", "Date of birth"), values)):
        lines.append(f'<text x="36" y="{134+i*74}" font-size="26">{key}</text>')
        lines.append(f'<text x="310" y="{134+i*74}" font-size="33">{escape(val)}</text>')
    lines.append('<text x="36" y="364" font-size="23">Training use only. Not a valid identity document.</text></g></svg>')
    return "".join(lines).encode("utf-8")


def _family(index, label):
    members = []
    for row in range(1, 4):
        dob = date(1976, 2, 2) + timedelta(days=index * 89 + row * 1740)
        nik = f"000000{dob:%d%m%y}{index:02d}{row:02d}"
        if index == 9:
            nik = f"000000000{index:02d}{row:02d}"
        if index == 3 and row == 2:
            nik = nik[:8] + "1299" + nik[12:]
        m = dict.fromkeys(MEMBER_FIELDS)
        m.update(row_number=row, full_name=f"SAMPLE {label} {chr(64+row)}",
                 nik_raw=nik, birth_date_raw=dob.strftime("%d-%m-%Y"), sex="L",
                 relationship_to_head="KEPALA KELUARGA" if row == 1 else "ANAK")
        members.append(m)
    household = dict.fromkeys(HOUSEHOLD_FIELDS)
    household.update(kk_number_raw=f"000000009900{index:04d}", head_name=members[0]["full_name"])
    return dict(schema_version="1.0", layout_family="legacy" if index == 9 else "modern",
                household=household, members=members, field_evidence=[], review_flags=[])


def _page(rows):
    page = dict(rec_texts=[], rec_polys=[], rec_scores=[])
    for position, member in enumerate(rows, 1):
        y = 90 * position
        for x, key in enumerate(("row_number", "full_name", "nik_raw", "birth_date_raw")):
            val = member[key]
            if val is None:
                continue
            left = x * 160
            page["rec_texts"].append(str(val))
            page["rec_scores"].append(0.99)
            page["rec_polys"].append([[left, y], [left+140, y], [left+140, y+18], [left, y+18]])
    return page


def _gates(doc, page):
    """Derive per-member evidence from the source alone, before reading any application."""
    job = {"id": "practice", "sha256": fingerprint(doc)}
    rows = doc["members"]
    flags = classify(doc, doc, doc, page, 0)
    cases = []
    for flag in flags:
        if flag["primary"]:
            m = rows[flag["row"]-1]
            cases.append(dict(job=job["id"], row=flag["row"], stored=m["nik_raw"],
                              source_sha256=job["sha256"], member_name=m["full_name"],
                              decision=None, revision=0))
    review = member_nik_outcomes(job, rows, cases, len(rows), len(cases))
    gates = {}
    for m, flag in zip(rows, flags, strict=True):
        row = m["row_number"]
        baseline = {**m, **doc["household"]}
        result = match_application(baseline, doc, review, page)
        gates[str(row)] = dict(
            source=job["sha256"], eligible=result["status"] == "ready",
            photo=result["checks"]["extraction"], pattern=result["checks"]["consistency"],
            next_step=result["next_step"], reason=result["quality_code"],
            date_parts=result["date_parts"], legacy=result["legacy_checks"],
            ordinal=flag["printed_ordinal"] == row, bound=flag["row_binding"] == "confirmed",
            birth=result["applicant_birth_evidence"], hold=flag["primary"],
        )
    return gates


def make_bundle():
    """Build a deterministic, entirely fictional set. No files, credentials or calls."""
    bundle = {}
    for i, label in enumerate(SAMPLES, 1):
        ref = f"KK-{i:02d}"
        doc = _family(i, label)
        rows = doc["members"]
        applicant = rows[0] if i == 1 else rows[2] if i == 6 else rows[1]
        printed = deepcopy(rows)
        if i == 4:
            printed[1]["row_number"] = None
        if i == 11:
            printed[1]["birth_date_raw"] = "01-02-1999"
        if i == 12:
            printed[2]["nik_raw"] = None
        assert_valid_payload(doc)
        gates = _gates(doc, _page(printed))
        app = {key: applicant.get(key, doc["household"].get(key)) for key in KEYS}
        identity = {key: applicant[key] for key in IDENTITY}
        if i == 2:
            identity["nik_raw"] = "0000000101909999"
        elif i == 5:
            app["birth_date_raw"] = "01-01-1990"
        elif i == 7:
            identity = {key: rows[0][key] for key in IDENTITY}
        elif i == 9:
            identity["nik_raw"] = "0000000101900902"
        elif i == 10:
            app["relationship_to_head"] = "LAINNYA"
        observations = {k: [dict(text=v, confidence=.99) for _ in range(2)] for k,v in identity.items()}
        if i == 8:
            observations["birth_date_raw"][1]["confidence"] = .4
        bundle[ref] = dict(ref=ref, kk=doc, gates=gates, application=app, ktp=scan_card(observations),
                           card=identity, card_sha=sha256(identity_image(identity)).hexdigest(),
                           ocr_sha=fingerprint(observations))
    return bundle
