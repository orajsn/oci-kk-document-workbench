"""Synthetic controls for printed identifier equivalence, independent of routing."""
import unittest

from kkpilot.application_matching import compare_identifier


SHORT = "0000001234567"
MODERN = "0000001234567890"
LONG_KK = "00000012345678901"
KEYS = ("nik_raw", "kk_number_raw")


class LegacyIdentifierTests(unittest.TestCase):
    def assert_pair(self, key, left, right, layout, allowed):
        for application, document in ((left, right), (right, left)):
            with self.subTest(key=key, layout=layout, application=application, document=document):
                actual = compare_identifier(key, application, document, layout)
                self.assertIn(actual, allowed)

    def test_legacy_grouping_preserves_each_digit(self):
        for key in KEYS:
            for value in ("000000 123456 7", "000000.123456.7", "000000-123456-7"):
                self.assert_pair(key, SHORT, value, "legacy", {"match"})
        self.assert_pair("kk_number_raw", LONG_KK, "000000.123456.78901", "legacy", {"match"})

    def test_sixteen_digits_still_match_on_both_layouts(self):
        for layout in ("modern", "legacy"):
            for key in KEYS:
                self.assert_pair(key, MODERN, "000000.123456 7890", layout, {"match"})

    def test_legacy_widths_are_specific_to_field_and_layout(self):
        for layout in ("modern", "legacy"):
            for key in KEYS:
                widths = {16}
                if layout == "legacy":
                    widths.add(13)
                    if key == "kk_number_raw":
                        widths.add(17)
                for width in range(1, 23):
                    value = ("0000001234567890123456")[:width]
                    expected = "match" if width in widths else "unverified"
                    with self.subTest(key=key, layout=layout, width=width):
                        self.assertEqual(compare_identifier(key, value, value, layout), expected)

    def test_unclassified_layout_does_not_enable_legacy_widths(self):
        for key in KEYS:
            self.assert_pair(key, SHORT, SHORT, "unknown", {"unverified"})

    def test_valid_but_changed_digit_is_a_difference(self):
        for key, value in (("nik_raw", SHORT), ("kk_number_raw", LONG_KK), ("nik_raw", MODERN)):
            for pos in range(len(value)):
                changed = value[:pos] + str((int(value[pos]) + 1) % 10) + value[pos + 1:]
                self.assert_pair(key, value, changed, "legacy", {"different"})

    def test_same_numeric_value_after_padding_is_not_the_same_identifier(self):
        for key in KEYS:
            self.assert_pair(key, SHORT, "000" + SHORT, "legacy", {"different", "unverified"})
        self.assert_pair("kk_number_raw", MODERN, "0" + MODERN, "legacy", {"different", "unverified"})

    def test_neither_prefix_nor_suffix_is_a_complete_match(self):
        for key in KEYS:
            self.assert_pair(key, MODERN, MODERN[:13], "legacy", {"different", "unverified"})
            self.assert_pair(key, MODERN, MODERN[-13:], "legacy", {"different", "unverified"})
        for fragment in (LONG_KK[:16], LONG_KK[-16:], LONG_KK[1:14]):
            self.assert_pair("kk_number_raw", LONG_KK, fragment, "legacy", {"different", "unverified"})

    def test_malformed_strings_cannot_be_cleaned_into_a_match(self):
        for key in KEYS:
            for separator in ("A", "O", "?", "*", "/", "+", "_", ",", "\t", "\n",
                              "\u00a0", "\u200b", "\u2013", "\u2212", "\uff0e"):
                bad = SHORT[:6] + separator + SHORT[6:]
                self.assert_pair(key, SHORT, bad, "legacy", {"unverified"})
                self.assertEqual(compare_identifier(key, bad, bad, "legacy"), "unverified")

    def test_unreadable_digit_cannot_be_filled_from_the_other_input(self):
        for key in KEYS:
            for mark in ("?", "X", "O", "\uff11", "\u0661"):
                damaged = SHORT[:6] + mark + SHORT[7:]
                self.assert_pair(key, SHORT, damaged, "legacy", {"unverified"})
                self.assertEqual(compare_identifier(key, damaged, damaged, "legacy"), "unverified")

    def test_empty_or_non_text_identifiers_are_unverified(self):
        for key in KEYS:
            for bad in (None, "", "   ", ".", 10**12, False):
                self.assert_pair(key, SHORT, bad, "legacy", {"unverified"})
                self.assertEqual(compare_identifier(key, bad, bad, "legacy"), "unverified")

    def test_slashes_match_only_in_supported_legacy_kk_groups(self):
        for plain, grouped in ((SHORT, "000000/12/34567"), (LONG_KK, "000000/1234/56/78901")):
            self.assert_pair("kk_number_raw", plain, grouped, "legacy", {"match"})
            self.assert_pair("kk_number_raw", grouped, grouped, "legacy", {"match"})
            self.assert_pair("nik_raw", plain, grouped, "legacy", {"unverified"})
            self.assert_pair("nik_raw", grouped, grouped, "legacy", {"unverified"})
            self.assert_pair("kk_number_raw", plain, grouped, "modern", {"unverified"})
        self.assert_pair("kk_number_raw", MODERN, "000000/123456/7890", "modern", {"unverified"})

    def test_unsupported_slash_groups_and_nineteen_digits_stay_unverified(self):
        for malformed in ("000000/123/4567", "000000/12/345/67", "000000//12/34567",
                          "000000/123456/78/90123", "0000001234567890123"):
            self.assert_pair("kk_number_raw", malformed, malformed, "legacy", {"unverified"})
