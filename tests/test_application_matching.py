"""Applicant identity and release policy on fictional cards, without Oracle or OCI calls."""
from copy import deepcopy
import unittest

from kkpilot.application_matching import match_application
from kkpilot.member_outcomes import member_nik_outcomes
from nik_router.routing import classify


def fixture():
    members = [{"row_number": n, "full_name": name, "nik_raw": f"000000120894020{n}",
                "birth_date_raw": "12-08-1994", "sex": "L", "relationship_to_head": "ANAK"}
               for n, name in enumerate(["FIKTIF SATU", "FIKTIF DUA"], 1)]
    doc = {"household": {"kk_number_raw": "0000000000000002"}, "members": members}
    app = {**members[1], **doc["household"], "full_name": "Fiktif  Dua", "birth_date_raw": "1994-08-12"}
    ocr = dict(rec_texts=[], rec_scores=[], rec_polys=[])
    for row in members:
        y = 90 * row["row_number"]
        for x, field in [(0, "row_number"), (140, "full_name"), (280, "nik_raw"), (420, "birth_date_raw")]:
            ocr["rec_texts"].append(str(row[field]))
            ocr["rec_scores"].append(0.99)
            ocr["rec_polys"].append([[x,y],[x+110,y],[x+110,y+18],[x,y+18]])
    return app,doc,ocr


class ApplicationMatchTests(unittest.TestCase):
    def setUp(self):
        self.app,self.doc,self.ocr=fixture()
        self.job={"id":"staging", "sha256":"b"*64}

    def project(self, cases=(), *, count=2):
        review=member_nik_outcomes(self.job,self.doc["members"],cases,count,len(cases))
        return match_application(self.app,self.doc,review,self.ocr)

    def swap(self):
        cases=[]
        numbers=[m["nik_raw"] for m in self.doc["members"]]
        for member,new in zip(self.doc["members"],reversed(numbers)):
            member["nik_raw"]=new
            cases.append(dict(job="staging",source_sha256="b"*64,stored=new,row=member["row_number"],
                              member_name=member["full_name"],decision=None,revision=0,legacy=False))
        return cases

    def test_conservative_normalization(self):
        original=deepcopy(self.doc)
        self.assertEqual(self.project()["status"],"ready")
        self.assertEqual(self.doc,original)
        self.app["nik_raw"]=self.app["nik_raw"][1:]
        self.assertEqual(self.project()["status"],"review")

    def test_dob_mismatch_without_nik_case(self):
        self.app["birth_date_raw"]="1994-08-13"
        current=self.project()
        self.assertEqual(current["status"],"review")
        self.assertEqual([f["key"] for f in current["fields"] if f["state"]=="different"],["birth_date_raw"])

    def test_duplicate_name_does_not_pick_first(self):
        self.doc["members"][0]["full_name"]=self.doc["members"][1]["full_name"]
        self.assertIsNone(self.project()["member_row"])
        self.assertEqual(self.project()["status"],"review")

    def test_missing_member_or_key_never_auto_matches(self):
        self.app.update(nik_raw=None,full_name="FIKTIF LAIN")
        self.assertIsNone(self.project()["member_row"])
        self.assertEqual(self.project()["status"],"review")

    def test_pending_receipt_is_not_zero_cases(self):
        self.assertEqual(self.project(count=None)["status"],"checking")

    def test_confirming_a_swap_does_not_release_it(self):
        cases=self.swap()
        for c in cases:
            c.update(decision={"action":"confirm"},revision=1)
        self.assertEqual(self.project(cases)["status"],"review")
        self.app["nik_raw"]=cases[1]["stored"]
        self.assertEqual(self.project(cases)["status"],"review")

    def test_two_independent_corrections(self):
        cases=self.swap()
        baseline=deepcopy(self.doc)
        self.assertEqual(self.project(cases)["member_row"],2)
        cases[1].update(decision={"action":"correct","value":"0000001208940202"},revision=1)
        self.assertEqual(self.project(cases)["status"],"review")
        cases[0].update(decision={"action":"correct","value":"0000001208940201"},revision=1)
        self.assertEqual(self.project(cases)["status"],"ready")
        self.assertEqual(self.doc,baseline)
        cases[0]["source_sha256"]="c"*64
        self.assertEqual(self.project(cases)["status"],"review")

    def test_request_photo_persists_until_resolved(self):
        cases=self.swap()
        cases[1].update(decision={"action":"unreadable"},revision=1)
        self.assertEqual(self.project(cases)["status"],"resubmit")

    def test_wrong_kk_and_relationship_do_not_clear(self):
        self.app.update(kk_number_raw="0000000000000003",relationship_to_head="ISTRI")
        result=self.project()
        self.assertEqual(result["status"],"review")
        self.assertEqual(sum(f["state"]=="different" for f in result["fields"]),2)

    def test_no_printed_date_cannot_be_replaced_by_nik(self):
        self.ocr["rec_texts"][-1] = "?"
        self.assertEqual(self.project()["status"], "review")

    def test_missing_ordinal_on_an_otherwise_clear_row(self):
        self.ocr["rec_texts"][-4] = ""
        self.assertEqual(self.project()["status"], "review")

    def test_missing_row_proof(self):
        self.ocr["rec_polys"]=[]
        self.assertEqual(self.project()["status"],"review")
