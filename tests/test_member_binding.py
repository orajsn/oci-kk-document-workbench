"""Synthetic family rows for the NIK ownership guard. No network or Oracle client."""

import copy
import unittest

from nik_router.legacy_print import confirmed, eligible_numbers
from nik_router.routing import classify, reread_clears


def rectangle(x, y):
    return [[x, y], [x + 90, y], [x + 90, y + 10], [x, y + 10]]


def card():
    return {
        'layout_family': 'modern',
        'members': [
            {'row_number': row, 'full_name': name, 'nik_raw': f'000000010101{row:04}',
             'birth_date_raw': '2001-01-01', 'sex': 'L'}
            for row, name in enumerate(('ALFA', 'BETA', 'GAMA'), start=1)
        ]
    }


def printed(doc):
    ocr = {'rec_texts': [], 'rec_scores': [], 'rec_polys': []}
    for member in doc['members']:
        y = 25 * member['row_number']
        ocr['rec_texts'].extend([member['full_name'], member['nik_raw']])
        ocr['rec_scores'].extend([0.99, 0.99])
        ocr['rec_polys'].extend([rectangle(10, y), rectangle(150, y)])
    return ocr


def agreeing_reread(flag, *, legacy_confirmed=False):
    return reread_clears(flag, state='returned', same=True, uncertain=False,
                         legacy_confirmed=legacy_confirmed)


class MemberBindingTests(unittest.TestCase):
    def setUp(self):
        self.doc = card()
        self.ocr = printed(self.doc)
        self.members = self.doc['members']

    def classify(self):
        # Both model passes agree on the saved result, including any error.
        before = copy.deepcopy(self.doc)
        flags = classify(self.doc, self.doc, self.doc, self.ocr, 0)
        self.assertEqual(self.doc, before)
        return flags

    def assert_conflicts(self, flags, affected):
        self.assertEqual({f['row'] for f in flags if f['primary']}, set(affected))
        for flag in flags:
            if flag['row'] in affected:
                self.assertEqual(flag['row_binding'], 'conflict')
                self.assertTrue(flag['structural'])
                self.assertIn('row_identity_conflict', flag['reasons'])
                self.assertFalse(agreeing_reread(flag))
            else:
                self.assertEqual(flag['row_binding'], 'confirmed')
                self.assertFalse(flag['reasons'])

    def repeat_header(self):
        self.doc['household'] = {'head_name': 'ALFA'}
        self.ocr['rec_texts'].extend(['Kepala keluarga', 'ALFA'])
        self.ocr['rec_scores'].extend([0.99, 0.99])
        self.ocr['rec_polys'].extend([rectangle(10, 1), rectangle(150, 1)])

    def test_header_duplicate_is_separate_from_the_member_table(self):
        self.repeat_header()
        self.assert_conflicts(self.classify(), set())
        first,second,_=self.members
        first['nik_raw'],second['nik_raw']=second['nik_raw'],first['nik_raw']
        self.assert_conflicts(self.classify(), {1,2})

    def test_unlabelled_duplicate_is_still_held(self):
        self.repeat_header()
        self.ocr['rec_texts'][-2] = 'Tidak diketahui'
        self.assertEqual(self.classify()[0]['row_binding'], 'unverified')

    def test_header_with_an_adjacent_number_is_ambiguous(self):
        self.repeat_header()
        self.ocr['rec_texts'].append('0000000101019999')
        self.ocr['rec_polys'].append(rectangle(290,1))
        self.ocr['rec_scores'].append(.999)
        self.assertEqual(self.classify()[0]['row_binding'], 'unverified')

    def test_low_confidence_header_label_does_not_clear_a_row(self):
        self.repeat_header()
        self.ocr['rec_scores'][-2]=.5
        self.assertEqual(self.classify()[0]['row_binding'], 'unverified')

    def test_distinct_rows_do_not_require_another_read(self):
        self.members.reverse()
        self.assert_conflicts(self.classify(), set())

    def test_same_birthday_and_missing_birthday_swaps_are_held(self):
        first, second, _ = self.members
        first['nik_raw'], second['nik_raw'] = second['nik_raw'], first['nik_raw']
        self.assert_conflicts(self.classify(), {1, 2})
        first['birth_date_raw'] = second['birth_date_raw'] = None
        self.assert_conflicts(self.classify(), {1, 2})

    def test_name_and_number_moved_together_violate_print_order(self):
        self.members[0]['row_number'], self.members[2]['row_number'] = 3, 1
        # The middle row is unchanged but conflicts with the order of both neighbors.
        self.assert_conflicts(self.classify(), {1, 2, 3})

    def test_three_way_number_rotation_is_held(self):
        numbers = [row['nik_raw'] for row in self.members]
        for member, value in zip(self.members, numbers[1:] + numbers[:1]):
            member['nik_raw'] = value
        self.assert_conflicts(self.classify(), {1, 2, 3})

    def test_missing_coordinates_are_held_without_claiming_a_swap(self):
        self.ocr.pop('rec_polys')
        for flag in self.classify():
            self.assertTrue(flag['primary'])
            self.assertFalse(flag['structural'])
            self.assertEqual(flag['row_binding'], 'unverified')
            self.assertIn('no_unique_row_anchor', flag['reasons'])
            self.assertFalse(agreeing_reread(flag))

    def test_repeated_nik_cannot_bind_to_either_member(self):
        self.members[1]['nik_raw'] = self.members[0]['nik_raw']
        flags = self.classify()
        for flag in flags[:2]:
            self.assertIn('duplicate', flag['reasons'])
            self.assertEqual(flag['row_binding'], 'unverified')
            self.assertFalse(agreeing_reread(flag))
        self.assertFalse(flags[2]['primary'])

    def test_ambiguous_name_cannot_prove_an_ownership_conflict(self):
        self.members[1]['full_name'] = self.members[0]['full_name']
        for flag in self.classify()[:2]:
            self.assertEqual(flag['row_binding'], 'unverified')
            self.assertTrue(flag['primary'])
            self.assertFalse(agreeing_reread(flag))

    def test_ordinary_reader_disagreement_still_allows_a_bound_reread(self):
        other = copy.deepcopy(self.doc)
        other['members'][0]['nik_raw'] = None
        flag = classify(self.doc, self.doc, other, self.ocr, 0)[0]
        self.assertTrue(flag['primary'])
        self.assertTrue(agreeing_reread(flag))
        self.assertFalse(reread_clears(flag, state='returned', same=True, uncertain=True))

    def test_only_correctly_bound_legacy_rows_can_use_the_legacy_rule(self):
        self.doc['layout_family'] = 'legacy'
        for member in self.members:
            member['nik_raw'] = f"000.000000.000{member['row_number']}"
        self.ocr = printed(self.doc)
        value = self.members[0]['nik_raw']
        flag = self.classify()[0]
        eligible = eligible_numbers(self.doc)
        legacy_ok = confirmed(eligible, flag['reasons'], value, value, 'returned', False)
        self.assertTrue(legacy_ok)
        self.assertTrue(agreeing_reread(flag, legacy_confirmed=legacy_ok))
        self.members[0]['nik_raw'], self.members[1]['nik_raw'] = self.members[1]['nik_raw'], value
        for swapped in self.classify()[:2]:
            self.assertEqual(swapped['row_binding'], 'conflict')
            self.assertFalse(agreeing_reread(swapped, legacy_confirmed=True))
