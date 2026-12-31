"""Source-bound decisions for the fictional three-document exercise."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import uuid

from .applicant_samples import BATCH, identity_image, make_bundle
from .repository import DomainError
from .three_sources import ACTIONS, VERSION, canon, evaluate, fingerprint, project


def conflict():
    raise DomainError("SOURCE_CHANGED", "Reload the application and check the latest record.", 409)


def source_receipt(case):
    return dict(policy=VERSION, simulation=True, batch=BATCH, ref=case["ref"], hosted_calls=0,
                source=fingerprint(case), ktp=case["ktp"], ktp_image=case["card_sha"],
                ocr=case["ocr_sha"], application=case["application"], kk=fingerprint(case["kk"]),
                proof=fingerprint(case["gates"]), initial=evaluate(case))


def review_event(body, case, actor):
    keys = {"expected_version", "action", "request_id", "source"}
    if not isinstance(body, dict) or set(body) != keys:
        raise DomainError("BAD_REQUEST", "Submit one action for the current version.", 400)
    key = body["request_id"]
    if not isinstance(key, str) or not re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", key
    ):
        raise DomainError("BAD_REQUEST", "Use a new request ID for a new decision.", 400)
    initial = evaluate(case)
    if (type(body["expected_version"]) is not int or body["expected_version"] != 1
            or body["source"] != fingerprint(case) or body["action"] not in initial["actions"]):
        conflict()
    event = dict(request_id=key, policy=VERSION, action=body["action"], batch=BATCH, ref=case["ref"],
                 scope="applicant", actor=actor, source=body["source"], row=initial["row"], expected_version=1)
    if event["action"] == "correct_application":
        field = next(f for f in initial["fields"] if f["key"] == "birth_date_raw")
        event.update(field=field["key"], old_value=field["application"], new_value=field["kk"])
    event["final_state"] = project(case, event)["state"]
    return event


def validate_event(event, case, actor):
    if not isinstance(event, dict) or not actor:
        conflict()
    request = {k: event.get(k) for k in ("expected_version", "action", "request_id", "source")}
    if review_event(request, case, actor) != event:
        conflict()


class PracticeStore:
    def __init__(self, actor, storage):
        self.actor = actor
        self.storage = storage
        self.batch = make_bundle()
        self.pin = fingerprint(self.batch)

    def check_batch(self, body):
        if body != {"batch": BATCH, "fingerprint": self.pin} or self.pin != fingerprint(self.batch):
            conflict()

    def snapshot(self):
        saved = self.existing()
        if saved and set(saved) != set(self.batch):
            conflict()
        items = []
        for ref, record in sorted(saved.items()):
            case = self.batch[ref]
            initial = evaluate(case)
            result = project(case, record["event"])
            row = dict(ref=ref, **record, **result)
            row.update(title=case["application"]["full_name"], members=len(case["kk"]["members"]),
                       initial_state=initial["state"], card_url=f"/api/cross/{ref}/ktp.svg",
                       household_holds=sum(g["hold"] for g in case["gates"].values()))
            if record["event"]:
                # Never replay action buttons or prefill when looking at an older version.
                row["before_review"] = {k: initial[k] for k in ("state", "checks", "reason", "fields", "row")}
            items.append(row)
        return dict(batch=BATCH, policy=VERSION, fingerprint=self.pin, simulated=True, storage=self.storage,
                    items=items, count=len(self.batch), action_labels=ACTIONS)

    def get(self, handler, path):
        if path == "/api/cross":
            handler._json(200, self.snapshot())
            return True
        hit = re.fullmatch(r"/api/cross/(KK-[0-9]{2})/ktp\.svg", path)
        if not hit or hit[1] not in self.batch:
            return False
        case = self.batch[hit[1]]
        image = identity_image(case["card"])
        if sha256(image).hexdigest() != case["card_sha"]:
            conflict()
        handler._headers(200, "image/svg+xml", len(image))
        handler.wfile.write(image)
        return True

    def post(self, handler, path):
        if path == "/api/cross/process":
            receipt = self.submit(handler._read_json(512))
        else:
            hit = re.fullmatch(r"/api/cross/(KK-[0-9]{2})/review", path)
            if not hit or hit[1] not in self.batch:
                return False
            receipt = self.review(hit[1], handler._read_json(768))
        handler._json(201 if receipt["created"] else 200, receipt)
        return True


class LocalPractice(PracticeStore):
    """Keep the comparison and the operator event in separate append-only rows."""

    def __init__(self, data_dir: Path):
        super().__init__("Practice reviewer", "SQLite")
        self.path = data_dir / "applicant-practice.sqlite3"
        with self.session(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS comparisons (ref TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS decisions (
                ref TEXT PRIMARY KEY REFERENCES comparisons(ref), request_id TEXT UNIQUE NOT NULL,
                event TEXT NOT NULL, recorded_at TEXT NOT NULL)""")

    @contextmanager
    def session(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _read(self, db):
        out = {}
        for ref, receipt, event, stamp, request_id in db.execute(
            "SELECT c.ref,c.receipt,d.event,d.recorded_at,d.request_id FROM comparisons c "
            "LEFT JOIN decisions d ON c.ref=d.ref ORDER BY c.ref"
        ):
            case = self.batch.get(ref)
            if not case or json.loads(receipt) != source_receipt(case):
                conflict()
            decision = json.loads(event) if event else None
            if event is not None:
                validate_event(decision, case, self.actor)
                if not stamp or request_id != decision["request_id"]:
                    conflict()
            out[ref] = dict(version=2 if decision else 1, source=fingerprint(case),
                            event=decision, recorded_at=stamp)
        if out and set(out) != set(self.batch):
            conflict()
        return out

    def existing(self):
        with self.session() as db:
            return self._read(db)

    def submit(self, body):
        self.check_batch(body)
        with self.session(write=True) as db:
            created = not self._read(db)
            if created:
                db.executemany("INSERT INTO comparisons(ref,receipt) VALUES (?,?)",
                               [(k, canon(source_receipt(v))) for k,v in self.batch.items()])
        return {"created": created, "count": len(self.batch)}

    def review(self, ref, body):
        if ref not in self.batch:
            conflict()
        event = review_event(body, self.batch[ref], self.actor)
        with self.session(write=True) as db:
            current = self._read(db).get(ref)
            if not current:
                conflict()
            if current["event"]:
                if current["event"] != event:
                    conflict()
                return {"created": False, "version": 2}
            try:
                db.execute("INSERT INTO decisions(ref,request_id,event,recorded_at) VALUES (?,?,?,?)",
                           (ref, event["request_id"], canon(event), datetime.now(timezone.utc).isoformat()))
            except sqlite3.IntegrityError:
                conflict()
            if self._read(db)[ref]["event"] != event:
                conflict()
        return {"created": True, "version": 2}
