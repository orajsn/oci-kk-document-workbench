"""Adversarial OCR layouts for member-level NIK ownership, using fictional data."""

import math
import unittest
from copy import deepcopy

from nik_router.routing import classify


NAMES = ("ALFA PINUS", "BETA PINUS")
NUMBERS = ("0000001403010001", "0000001403010002")


def household(names=NAMES):
    return {
        "layout_family": "modern",
        "household": {"head_name": names[0], "kk_number_raw": "0000000000000099"},
        "members": [
            {"row_number": row, "full_name": name, "nik_raw": number,
             "birth_date_raw": "2001-03-14", "sex": "L"}
            for row, (name, number) in enumerate(zip(names, NUMBERS), start=1)
        ],
    }


def page(names=NAMES, ordinals=(1, 2), angle=0, repeated_names=True):
    """Place words independently of model output. Rotate their centers around the left margin."""
    ocr = {"rec_texts": [], "rec_polys": [], "rec_scores": []}
    slope = math.tan(math.radians(angle))

    def word(value, x, baseline, width, score=0.99):
        y = baseline + (x + width / 2) * slope
        ocr["rec_texts"].append(value)
        ocr["rec_scores"].append(score)
        ocr["rec_polys"].append([[x, y], [x + width, y], [x + width, y + 16], [x, y + 16]])

    word("KARTU KELUARGA", 290, 50, 170)
    if repeated_names:
        word("Nama Kepala Keluarga", 20, 100, 175)
        word(NAMES[0], 230, 100, 120)

    word("No", 24, 166, 24)
    word("Nama Lengkap", 80, 166, 145)
    word("NIK", 325, 166, 60)
    word("Tanggal Lahir", 620, 166, 132)
    for row, (ordinal, name, nik) in enumerate(zip(ordinals, names, NUMBERS)):
        y = 210 + row * 48
        word(str(ordinal), 24, y, 16)
        word(name, 80, y, 120)
        word(nik, 325, y, 188)
        word("14-03-2001", 620, y, 120)

    if repeated_names:
        word("Nama Orang Tua", 480, 490, 170)
        word("Ayah", 480, 525, 70)
        word("Ibu", 700, 525, 50)
        for row, parent_name in enumerate(reversed(NAMES)):
            y = 565 + row * 48
            word(str(row + 1), 24, y, 16)
            word(parent_name, 480, y, 120)
    return ocr


class GeometryEdgeTests(unittest.TestCase):
    def route(self, ocr, doc=None, angle=0):
        saved = household() if doc is None else doc
        before = deepcopy(saved)
        flags = classify(saved, deepcopy(saved), deepcopy(saved), ocr, angle)
        self.assertEqual(saved, before, "Routing must preserve the model snapshot")
        self.assertEqual([f["row"] for f in flags], [1, 2])
        return flags

    def assert_bound(self, flags):
        self.assertEqual([f["row_binding"] for f in flags], ["confirmed", "confirmed"])
        self.assertFalse(any(f["primary"] for f in flags))

    def assert_held(self, flag):
        self.assertTrue(flag["primary"], flag)
        self.assertNotEqual(flag["row_binding"], "confirmed", flag)

    def test_header_and_lower_parent_table_do_not_shadow_printed_members(self):
        self.assert_bound(self.route(page()))

    def test_missing_ocr_spaces_only_with_unique_name_on_cross_checked_row(self):
        self.assert_bound(self.route(page(names=("ALFAPINUS", "BETAPINUS"))))

    def test_tilt_in_both_directions(self):
        for angle in (-4.0, 4.0):
            with self.subTest(angle=angle):
                self.assert_bound(self.route(page(angle=angle), angle=angle))

    def test_same_birthday_and_sex_cannot_hide_a_swap(self):
        doc = household()
        first, second = doc["members"]
        first["nik_raw"], second["nik_raw"] = second["nik_raw"], first["nik_raw"]
        for flag in self.route(page(), doc):
            self.assert_held(flag)

    def test_two_members_with_the_same_name_are_ambiguous(self):
        names = ("ALFA PINUS", "ALFA PINUS")
        for flag in self.route(page(names=names, repeated_names=False), household(names)):
            self.assert_held(flag)

    def test_removing_spaces_must_not_conflate_two_different_people(self):
        doc = household(("ALFA PINUS", "ALF APINUS"))
        ocr = page(names=("ALFAPINUS", "ALFAPINUS"), repeated_names=False)
        for flag in self.route(ocr, doc):
            self.assert_held(flag)

    def test_competing_number_in_same_cell_holds_that_member(self):
        ocr = page()
        index = ocr["rec_texts"].index(NUMBERS[1])
        ocr["rec_texts"].append("0000001403019999")
        ocr["rec_scores"].append(0.995)
        ocr["rec_polys"].append(deepcopy(ocr["rec_polys"][index]))
        self.assert_held(self.route(ocr)[1])

    def test_wrong_printed_ordinals_override_agreeing_model_passes(self):
        for flag in self.route(page(ordinals=(2, 1))):
            self.assert_held(flag)

    def test_missing_name_in_main_table_cannot_borrow_a_parent_name(self):
        ocr = page()
        index = ocr["rec_texts"].index(NAMES[1])
        for column in ocr.values():
            del column[index]
        self.assert_held(self.route(ocr)[1])

    def test_missing_coordinates_cannot_be_replaced_by_token_order(self):
        ocr = page()
        del ocr["rec_polys"]
        for flag in self.route(ocr):
            self.assert_held(flag)

    def test_weak_name_token_in_member_row_cannot_borrow_strong_parent_token(self):
        ocr = page()
        ocr["rec_scores"][ocr["rec_texts"].index(NAMES[1])] = 0.35
        self.assert_held(self.route(ocr)[1])



    def test_faint_ordinal_is_not_a_contradiction_for_an_exact_unique_pair(self):
        data=page(repeated_names=False)
        data["rec_scores"][data["rec_texts"].index("2")] = .58
        flag=self.route(data)[1]
        self.assertEqual(flag["row_binding"], "confirmed")
        self.assertIsNone(flag["printed_ordinal"])

    def test_faint_ordinal_cannot_release_repeated_or_joined_name(self):
        data = page(names=("ALFAPINUS", "BETAPINUS"))
        data["rec_scores"][data["rec_texts"].index("2")] = .58
        self.assert_held(self.route(data)[1])

    def test_incomplete_column_and_no_ordinal_cannot_certify_row(self):
        data=page(repeated_names=False)
        data["rec_scores"][data["rec_texts"].index("2")]=.4
        data["rec_texts"][data["rec_texts"].index(NUMBERS[0])]="?"
        self.assert_held(self.route(data)[1])

    def test_moved_pair_is_held_when_other_name_is_unreadable(self):
        data=page(repeated_names=False)
        data["rec_texts"][data["rec_texts"].index(NAMES[0])]="?"
        data["rec_scores"][data["rec_texts"].index("2")]=.4
        d=household()
        d["members"][0]["row_number"]=2
        d["members"][1]["row_number"]=1
        d["members"].reverse()
        result=self.route(data,d)
        self.assert_held(result[0])
        self.assertEqual(result[0]["column_rank"],2)
