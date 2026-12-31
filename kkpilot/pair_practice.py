"""Two-source practice with generated cards and an append-only SQLite review log."""
from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import re
import sqlite3
import uuid

from nik_router.routing import classify

from .application_matching import match_application
from .member_outcomes import member_nik_outcomes
from .repository import DomainError


SCOPE = "kk-practice-v1"
JOB = r"([a-f0-9-]{36})"
FIELD = r"([a-f0-9]{24})"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conflict():
    raise DomainError("VERSION_CONFLICT", "This record changed. Check the latest decision.", 409)


def _missing():
    raise DomainError("NOT_FOUND", "Practice record not found.", 404)


def _request(body):
    token = body.get("request_id")
    if not isinstance(token, str) or not re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", token
    ):
        raise DomainError("INVALID_RECEIPT", "Use a new request ID for each operation.")
    return token


def _fixture(number):
    """Keep the simulated print independent of mistakes introduced by the reader."""
    ref = f"APP-{number:03d}"
    rows = []
    for n, label in enumerate(("HEAD", "APPLICANT"), 1):
        day, month = 3 + n, 2 * number + n
        rows.append(dict(
            row_number=n, full_name=f"EXAMPLE {label} {number}",
            nik_raw=f"000000{day:02d}{month:02d}80{number:02d}{n:02d}",
            birth_date_raw=f"{day:02d}-{month:02d}-1980", sex="L",
            relationship_to_head="HEAD" if n == 1 else "CHILD",
        ))
    house = dict(kk_number_raw=f"000000000000{number:04d}", head_name=rows[0]["full_name"])
    app = {**house, **rows[1], "ref": ref}
    doc = dict(layout_family="modern", household=house, members=deepcopy(rows))
    if number == 2:
        for row, other in zip(doc["members"], reversed(rows)):
            row["nik_raw"] = other["nik_raw"]
    elif number == 3:
        app["birth_date_raw"] = "06-08-1980"
    elif number == 4:
        doc["members"][1]["nik_raw"] = rows[1]["nik_raw"][:-1] + "8"
        rows[1]["nik_raw"] = rows[1]["nik_raw"][:-1] + "?"
    elif number == 5:
        app.update(full_name="EXAMPLE ABSENT", nik_raw="0000000512800503")

    # The printed rows and geometry share the same column positions.
    cells = []
    ocr = dict(rec_texts=[], rec_scores=[], rec_polys=[])
    for member in rows:
        y = 120 + 60 * member["row_number"]
        for field, x, width in COLUMNS:
            value = str(member[field])
            cells.append((x, y, value))
            ocr["rec_texts"].append(value)
            ocr["rec_scores"].append(.2 if "?" in value else .99)
            ocr["rec_polys"].append([[x, y-20], [x+width, y-20], [x+width, y+3], [x, y+3]])
    return dict(application=app, extraction=doc, cells=cells, ocr=ocr)


COLUMNS = (("row_number", 18, 28), ("full_name", 85, 275),
           ("nik_raw", 385, 240), ("birth_date_raw", 650, 165),
           ("relationship_to_head", 840, 125))


def _card(sample, row=None, digits_only=False):
    """No uploaded file is ever served. Only the fixed practice template is rendered."""
    if row is None:
        bounds = (0, 0, 1000, 280)
    else:
        bounds = (375, 85+60*row, 260, 48) if digits_only else (0, 85+60*row, 1000, 48)
    x, y, width, height = bounds
    cells = [(18, 39, "FAMILY CARD / FICTIONAL TRAINING DATA"),
             (18, 82, "KK " + sample["extraction"]["household"]["kk_number_raw"])]
    cells.extend((left, 130, title) for (_, left, _), title in
                 zip(COLUMNS, ("Row", "Full name", "NIK", "Birth date", "Relation")))
    cells.extend(sample["cells"])
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="{x} {y} {width} {height}">',
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="white"/>',
        '<g font-family="monospace" font-size="21" fill="#103350">',
    ]
    for left, top, text in cells:
        if x <= left < x + width and y <= top < y + height:
            lines.append(f'<text x="{left}" y="{top}">{escape(text)}</text>')
    return ("".join(lines) + "</g></svg>").encode()


def _image(handler, data):
    handler._headers(200, "image/svg+xml", len(data))
    handler.wfile.write(data)


class PairPractice:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "pair-practice.sqlite3"
        self.samples = {f"APP-{i:03d}": _fixture(i) for i in range(1, 6)}
        with self._session(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS applications (
                job TEXT PRIMARY KEY, ref TEXT NOT NULL, fingerprint TEXT NOT NULL, created TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviews (
                job TEXT NOT NULL REFERENCES applications(job), target TEXT NOT NULL,
                revision INTEGER NOT NULL, request_id TEXT UNIQUE NOT NULL,
                action TEXT NOT NULL, value TEXT, recorded TEXT NOT NULL,
                PRIMARY KEY (job,target,revision))""")

    @contextmanager
    def _session(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    def _sample(self, ref):
        if not isinstance(ref, str) or ref not in self.samples:
            raise DomainError("INVALID_SAMPLE", "Choose a listed practice application.")
        return self.samples[ref]

    @staticmethod
    def _fingerprint(sample):
        return _digest(_card(sample) + json.dumps(sample, sort_keys=True).encode())

    def submit(self, body):
        if set(body) - {"request_id", "ref", "content_base64"}:
            raise DomainError("INVALID_REQUEST", "Use the supplied practice card.")
        ref = body.get("ref")
        sample = self._sample(ref)
        token = _request(body)
        if "content_base64" in body:
            try:
                image = base64.b64decode(body["content_base64"], validate=True)
            except (TypeError, ValueError, binascii.Error):
                raise DomainError("INVALID_IMAGE", "The sample could not be decoded.") from None
            if image != _card(sample):
                raise DomainError("WRONG_SOURCE", "Choose the original image for this application.", 422)
        job = str(uuid.uuid5(uuid.NAMESPACE_URL, SCOPE + "/" + token))
        fingerprint = self._fingerprint(sample)
        with self._session(write=True) as db:
            previous = db.execute("SELECT ref,fingerprint FROM applications WHERE job=?", (job,)).fetchone()
            if previous and tuple(previous) != (ref, fingerprint):
                _conflict()
            if not previous:
                db.execute("INSERT INTO applications VALUES(?,?,?,?)", (job, ref, fingerprint, _now()))
        return dict(job=job, request_id=token, created=previous is None)

    def _record(self, db, row):
        if row is None:
            _missing()
        job, ref = row["job"], row["ref"]
        sample = self._sample(ref)
        if row["fingerprint"] != self._fingerprint(sample):
            _conflict()
        source = _digest(_card(sample))
        latest = {}
        for event in db.execute("SELECT * FROM reviews WHERE job=? ORDER BY revision", (job,)):
            latest[event["target"]] = event
        doc, app = sample["extraction"], sample["application"]
        cases = []
        for flag in classify(doc, doc, doc, sample["ocr"], 0):
            if not flag["primary"]:
                continue
            n = flag["row"]
            member = doc["members"][n-1]
            key = _digest(f"{job}/{n}".encode())[:24]
            prior = latest.get(key)
            decision = None
            if prior:
                decision = dict(action=prior["action"], value=prior["value"], operator="Local reviewer",
                                time=prior["recorded"], request_id=prior["request_id"])
            path = f"/api/matching/{job}/row/{n}"
            swapped = flag["row_binding"] == "conflict"
            cases.append(dict(
                key=key, job=job, row=n, source_sha256=source, stored=member["nik_raw"],
                member_name=member["full_name"], revision=prior["revision"] if prior else 0,
                topic="Check the member row" if swapped else "Check the printed digits",
                reasons=["This NIK appears on a different row. Check the printed name and all digits."
                         if swapped else "Part of the NIK is obscured. Request a clearer card if uncertain."],
                context=path+"/context.svg", image=path+"/nik.svg", decision=decision,
            ))
        outcomes = member_nik_outcomes({"id": job, "sha256": source}, doc["members"], cases,
                                       len(doc["members"]), len(cases))
        match = match_application(app, doc, outcomes, sample["ocr"])
        action, label = None, None
        if not cases and match["status"] == "review":
            if match["member_row"] is None:
                action, label = "request_document", "Request a card that lists this applicant."
            else:
                action, label = "verify_application", "Check the discrepancy with the applicant."
        follow = latest.get("followup")
        saved = (dict(label=label, time=follow["recorded"], request_id=follow["request_id"])
                 if follow else None)
        base = f"/api/matching/{job}"
        return dict(job=job, ref=ref, name=app["full_name"], synthetic=True, source_sha256=source,
                    created=row["created"], image=base+"/source.svg", detail_url=base+"/source.svg",
                    export_url=base+"/export", version=2 if follow else 1, cases=cases,
                    next_action=action, followup_label=label, followup=saved, **match)

    def _load(self, db, job):
        return self._record(db, db.execute("SELECT * FROM applications WHERE job=?", (job,)).fetchone())

    def get_record(self, job):
        with self._session() as db:
            return self._load(db, job)

    def save(self, job, body, field=None):
        token = _request(body)
        target = field or "followup"
        fields = {"request_id", "action", "expected_version"} if not field else {
            "request_id", "action", "value", "source_job_id", "expected_revision"}
        expected = body.get("expected_revision" if field else "expected_version")
        action, value = body.get("action"), body.get("value")
        if (set(body) != fields or type(expected) is not int or not 0 <= expected < 2**31
                or not isinstance(action, str) or (field and body["source_job_id"] != job)):
            raise DomainError("INVALID_REVIEW", "Open the original application before saving.")
        with self._session(write=True) as db:
            current = self._load(db, job)
            prior = db.execute("SELECT * FROM reviews WHERE request_id=?", (token,)).fetchone()
            if prior:
                if (prior["job"], prior["target"], prior["action"], prior["value"], prior["revision"]) != (
                        job, target, action, value, expected+1):
                    _conflict()
            else:
                if field:
                    case = next((c for c in current["cases"] if c["key"] == field), None)
                    if case is None:
                        _missing()
                    if expected != case["revision"]:
                        _conflict()
                    if action == "correct":
                        if not isinstance(value, str) or not re.fullmatch("000000[0-9]{10}", value) or value == case["stored"]:
                            raise DomainError("INVALID_REVIEW", "Enter a different 16-digit practice NIK beginning with six zeros.")
                    elif action not in ("confirm", "unreadable") or value is not None:
                        raise DomainError("INVALID_REVIEW", "Select a review action.")
                elif (current["followup"] or not current["next_action"]
                      or action != current["next_action"] or expected != current["version"]):
                    _conflict()
                db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?)",
                           (job, target, expected+1, token, action, value, _now()))
        return {("revision" if field else "version"): expected+1, "request_id": token, "created": not prior}

    def get(self, handler, path, query):
        if path == "/api/matching":
            samples = [dict(ref=ref, name=s["application"]["full_name"], filename=ref+".svg",
                            image=f"/api/matching/sample/{ref}.svg") for ref, s in self.samples.items()]
            keys = ("job", "ref", "name", "created", "status", "household_status", "next_step", "reason")
            jobs = []
            with self._session() as db:
                for row in db.execute("SELECT * FROM applications ORDER BY created DESC"):
                    item = self._record(db, row)
                    jobs.append({k:item[k] for k in keys})
            handler._json(200, dict(applications=samples, jobs=jobs))
            return True
        sample = re.fullmatch(r"/api/matching/sample/(APP-[0-9]{3})\.svg", path)
        if sample:
            _image(handler, _card(self._sample(sample[1])))
            return True
        match = re.fullmatch(r"/api/matching/"+JOB+r"(?:/(export|source\.svg|row/([12])/(nik|context)\.svg))?", path)
        if not match:
            return False
        data = self.get_record(match[1])
        if match[2] == "export":
            data["prefill"] = ({f["key"]: f["effective"] for f in data["fields"]}
                               if data["status"] == "ready" else None)
            handler._json(200, data, filename=data["ref"]+"-matching.json")
        elif match[2]:
            if query.get("job", [match[1]]) != [match[1]]:
                _missing()
            row = int(match[3]) if match[3] else None
            _image(handler, _card(self.samples[data["ref"]], row, match[4] == "nik"))
        else:
            handler._json(200, data)
        return True

    def post(self, handler, path):
        follow = re.fullmatch(r"/api/matching/"+JOB+"/followup", path)
        nik = re.fullmatch(r"/api/nik-review/"+FIELD+"/decision", path)
        if path == "/api/matching/submit":
            result = self.submit(handler._read_json(32768))
        elif follow:
            result = self.save(follow[1], handler._read_json(1024))
        elif nik:
            body = handler._read_json(1024)
            job = body.get("source_job_id")
            if not isinstance(job, str) or not re.fullmatch(JOB, job):
                _missing()
            result = self.save(job, body, nik[1])
        else:
            return False
        handler._json(201 if result["created"] else 200, result)
        return True
