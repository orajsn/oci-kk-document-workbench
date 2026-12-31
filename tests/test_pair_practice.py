"""Exercise generated cards and review receipts without a cloud account."""
import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
import uuid
from xml.etree import ElementTree

from kkpilot.pair_practice import PairPractice
from kkpilot.repository import DomainError


def token():
    return str(uuid.uuid4())


class Response:
    def __init__(self, body=None):
        self.body = body
        self.wfile = BytesIO()

    def _headers(self, status, mime, length):
        self.status, self.mime, self.length = status, mime, length

    def _json(self, status, value, **options):
        self.status, self.value = status, value

    def _read_json(self, limit):
        return self.body


class PairPracticeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.store = PairPractice(self.path)

    def start(self, ref):
        return self.store.submit(dict(ref=ref, request_id=token()))["job"]

    def get(self, path, **query):
        response = Response()
        self.assertTrue(self.store.get(response, path, query))
        self.assertEqual(response.status, 200)
        return response

    def test_source_and_submission_are_bound(self):
        original = self.get("/api/matching").value
        self.assertEqual(len(original["applications"]), 5)
        self.assertEqual(original["jobs"], [])
        app = original["applications"][0]
        image = self.get(app["image"])
        self.assertEqual(image.mime, "image/svg+xml")
        svg = image.wfile.getvalue()
        ElementTree.fromstring(svg)
        body = dict(ref=app["ref"], request_id=token(), content_base64=base64.b64encode(svg).decode())
        first = self.store.submit(body)
        self.assertTrue(first["created"])
        self.assertEqual(first["job"], str(uuid.uuid5(uuid.NAMESPACE_URL, "kk-practice-v1/" + body["request_id"])))
        self.assertFalse(self.store.submit(body)["created"])
        with self.assertRaises(DomainError):
            self.store.submit({**body, "content_base64": base64.b64encode(svg+b" ").decode()})
        with self.assertRaises(DomainError):
            self.store.submit(dict(ref="APP-002", request_id=body["request_id"]))
        self.assertEqual(len(self.get("/api/matching").value["jobs"]), 1)

    def test_swap_requires_both_corrections(self):
        job = self.start("APP-002")
        detail = "/api/matching/" + job
        original = self.get(detail).value
        self.assertEqual(original["status"], "review")
        self.assertEqual(len(original["cases"]), 2)
        for case, value in zip(original["cases"], ["0000000405800201", "0000000506800202"]):
            self.assertIsNone(self.get(detail + "/export").value["prefill"])
            with self.assertRaises(DomainError):
                self.get(case["image"], job=[token()])
            crop = self.get(case["image"], job=[job]).wfile.getvalue()
            self.assertIn(value.encode(), crop)
            self.assertNotIn(case["stored"].encode(), crop)
            address = "/api/nik-review/" + case["key"] + "/decision"
            correction = dict(action="correct", source_job_id=job, expected_revision=0,
                              value=value, request_id=token())
            for expected_status in (201, 200):
                response = Response(correction)
                self.assertTrue(self.store.post(response, address))
                self.assertEqual(response.status, expected_status)
                self.assertEqual(response.value["request_id"], correction["request_id"])
                self.assertEqual(response.value["revision"], 1)
            with self.assertRaises(DomainError) as err:
                self.store.save(job, {**correction, "request_id": token()}, case["key"])
            self.assertEqual(err.exception.status, 409)

        self.store = PairPractice(self.path)
        final = self.get(detail + "/export").value
        self.assertEqual(final["status"], "ready")
        self.assertEqual(final["prefill"]["nik_raw"], "0000000506800202")
        self.assertEqual(final["cases"][1]["decision"]["request_id"], correction["request_id"])
        self.assertEqual(final["cases"][1]["stored"], original["cases"][1]["stored"])

    def test_followup_is_idempotent_and_never_releases(self):
        for ref, action in (("APP-003", "verify_application"), ("APP-005", "request_document")):
            job = self.start(ref)
            path = "/api/matching/" + job
            self.assertEqual(self.get(path).value["next_action"], action)
            note = dict(request_id=token(), action=action, expected_version=1)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: self.store.save(job, note), range(2)))
            self.assertEqual(sum(r["created"] for r in results), 1)
            opened = self.get(path + "/export").value
            self.assertEqual(opened["version"], 2)
            self.assertIsNone(opened["prefill"])
            self.assertEqual(opened["followup"]["request_id"], note["request_id"])
            with self.assertRaises(DomainError):
                self.store.save(job, {**note, "request_id": token()})

    def test_unreadable_and_conflicting_receipts(self):
        job = self.start("APP-004")
        case = self.store.get_record(job)["cases"][0]
        request = dict(source_job_id=job, action="unreadable", value=None, request_id=token(), expected_revision=0)
        self.store.save(job, request, case["key"])
        for changes in (dict(action="confirm"), dict(expected_revision=1), dict(source_job_id=token())):
            with self.assertRaises(DomainError):
                self.store.save(job, {**request, **changes}, case["key"])
        record = self.get("/api/matching/" + job + "/export").value
        self.assertEqual(record["status"], "resubmit")
        self.assertIsNone(record["prefill"])

    def test_other_job_cannot_supply_a_member_decision(self):
        job = self.start("APP-002")
        other = self.start("APP-002")
        case = self.store.get_record(job)["cases"][0]
        request = dict(source_job_id=other, action="confirm", value=None, request_id=token(), expected_revision=0)
        with self.assertRaises(DomainError):
            self.store.save(other, request, case["key"])
        self.assertEqual(self.store.get_record(job)["cases"][0]["revision"], 0)
