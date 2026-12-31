"""Check that only unrelated pending cases can be excluded from applicant review."""
from copy import deepcopy
import unittest

from kkpilot.application_matching import match_application
from kkpilot.member_outcomes import member_nik_outcomes


def printed_rows(members):
    """Independent source coordinates, frozen before any simulated reader error."""
    ocr = {"rec_texts": [], "rec_scores": [], "rec_polys": []}
    for member in members:
        y = 80 * member["row_number"]
        for key, x, width in (
            ("row_number", 12, 14),
            ("full_name", 54, 147),
            ("nik_raw", 235, 190),
            ("birth_date_raw", 470, 125),
            ("relationship_to_head", 630, 180),
        ):
            ocr["rec_texts"].append(str(member[key]))
            ocr["rec_scores"].append(0.995)
            ocr["rec_polys"].append(
                [[x, y], [x + width, y], [x + width, y + 20], [x, y + 20]]
            )
    return ocr


class ApplicantScopeTests(unittest.TestCase):
    def setUp(self):
        self.job = {"id": "scope-test", "sha256": "c" * 64}
        self.members = [
            dict(row_number=1, full_name="CONTOH SATU", nik_raw="0000001707950101",
                 birth_date_raw="17-07-1995", sex="L", relationship_to_head="KEPALA KELUARGA"),
            dict(row_number=2, full_name="CONTOH DUA", nik_raw="0000001707950102",
                 birth_date_raw="17-07-1995", sex="L", relationship_to_head="FAMILI LAIN"),
        ]
        self.doc = {
            "layout_family": "modern",
            "household": {"kk_number_raw": "0000000000000042", "head_name": "CONTOH SATU"},
            "members": self.members,
        }
        self.app = {
            "ref": "SIM-42",
            "full_name": "Contoh Dua",
            "nik_raw": self.members[1]["nik_raw"],
            "birth_date_raw": "1995-07-17",
            "relationship_to_head": "FAMILI LAIN",
            "kk_number_raw": self.doc["household"]["kk_number_raw"],
        }
        self.ocr = printed_rows(self.members)

    def case(self, row, decision=None):
        member = self.members[row - 1]
        return dict(job=self.job["id"], source_sha256=self.job["sha256"],
                    member_name=member["full_name"], row=row, stored=member["nik_raw"],
                    decision=decision, revision=int(decision is not None), legacy=False)

    def evaluate(self, *cases, routed_count=2):
        review = member_nik_outcomes(self.job, self.members, cases, routed_count, len(cases))
        inputs = (self.app, self.doc, review, self.ocr)
        original = deepcopy(inputs)
        result = match_application(*inputs)
        self.assertEqual(inputs, original)
        return result

    def test_unrelated_member_pending_or_unreadable(self):
        for decision in (None, {"action": "unreadable"}):
            with self.subTest(decision=decision):
                result = self.evaluate(self.case(1, decision))
                self.assertEqual(result["member_row"], 2)
                self.assertEqual(result["status"], "ready")
                self.assertNotEqual(result["household_status"], "ready")
                self.assertTrue(all(f["state"] == "match" for f in result["fields"]))

    def test_applicant_case_still_blocks(self):
        self.assertEqual(self.evaluate(self.case(2))["status"], "review")
        result = self.evaluate(self.case(2, {"action": "unreadable"}))
        self.assertEqual(result["status"], "resubmit")
        self.assertNotEqual(result["household_status"], "ready")

    def test_wait_for_receipt_and_reject_unrelated_case_from_another_source(self):
        self.assertEqual(self.evaluate(routed_count=None)["status"], "checking")
        for change in ({"job": "different-job"}, {"source_sha256": "a" * 64}):
            with self.subTest(change=change):
                case = self.case(1)
                case.update(change)
                self.assertEqual(self.evaluate(case)["status"], "review")

    def test_pending_member_sharing_applicant_number_is_not_unrelated(self):
        self.members[0]["nik_raw"] = self.app["nik_raw"]
        result = self.evaluate(self.case(1))
        self.assertEqual(result["status"], "review")

    def test_app_and_both_confirmations_agree_on_wrong_printed_owner(self):
        first, applicant = self.members
        first["nik_raw"], applicant["nik_raw"] = applicant["nik_raw"], first["nik_raw"]
        self.app["nik_raw"] = applicant["nik_raw"]
        result = self.evaluate(self.case(1, {"action": "confirm"}),
                               self.case(2, {"action": "confirm"}))
        self.assertEqual(result["status"], "review")

    def test_correcting_only_the_applicant_in_a_swap_does_not_release_it(self):
        first, applicant = self.members
        first["nik_raw"], applicant["nik_raw"] = applicant["nik_raw"], first["nik_raw"]
        applicant_fix = self.case(2, {"action": "correct", "value": first["nik_raw"]})
        self.assertEqual(self.evaluate(self.case(1), applicant_fix)["status"], "review")
        other_fix = self.case(1, {"action": "correct", "value": applicant["nik_raw"]})
        result = self.evaluate(other_fix, applicant_fix)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["household_status"], "ready")

    def test_duplicate_applicant_name_cannot_be_disambiguated_by_dropping_pending_row(self):
        self.members[0]["full_name"] = self.members[1]["full_name"]
        result = self.evaluate(self.case(1))
        self.assertIsNone(result["member_row"])
        self.assertEqual(result["status"], "review")

    def test_matching_application_and_reader_cannot_override_date_conflict(self):
        self.members[1]["birth_date_raw"] = "18-07-1995"
        self.app["birth_date_raw"] = "1995-07-18"
        self.assertEqual(self.evaluate(self.case(1))["status"], "review")

    def test_aligned_names_and_nik_but_printed_date_disagrees(self):
        # Keep the application, model and NIK mutually consistent. Only the
        # date printed in the applicant's own row contradicts that reading.
        printed = deepcopy(self.members)
        printed[1]["birth_date_raw"] = "17-07-1895"
        self.ocr = printed_rows(printed)
        self.assertEqual(self.evaluate(self.case(1))["status"], "review")



    def test_faint_ordinal_never_releases_applicant(self):
        self.ocr["rec_scores"][5] = .55
        self.assertEqual(self.evaluate()["status"], "review")

    def test_unclear_date_never_releases_applicant(self):
        self.ocr["rec_scores"][8] = .51
        self.assertEqual(self.evaluate()["status"], "review")

    def test_duplicate_date_candidates_do_not_count_as_proof(self):
        for k in self.ocr:
            self.ocr[k].append(deepcopy(self.ocr[k][8]))
        self.assertEqual(self.evaluate()["status"], "review")
