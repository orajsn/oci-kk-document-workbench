import copy
import unittest
from kkpilot.member_outcomes import member_nik_outcomes

class MemberOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.job = dict(id='sample', sha256='1'*64)
        self.raw = '000000000000001'
        self.value = '0000000000000001'
        self.members = [dict(row_number=2, full_name='Test Two', nik_raw=self.raw),
                        dict(row_number=1, full_name='Test One', nik_raw='0000000000000002')]
        self.case = dict(job='sample', source_sha256='1'*64, row=2, member_name='TEST TWO',
                         stored=self.raw, legacy=False, revision=2, decision=dict(action='correct',value=self.value))
    def outcome(self, members=None, cases=None, total=2, count=1):
        return member_nik_outcomes(self.job, self.members if members is None else members,
                                   [self.case] if cases is None else cases,total,count)
    def test_row_source_and_original_remain_independent(self):
        before=copy.deepcopy(self.members)
        rows=self.outcome()['members']
        self.assertEqual((rows[0]['row_number'], rows[0]['effective_nik'], rows[0]['decision_revision']), (2,self.value,2))
        self.assertEqual(rows[1]['status'],'stored_without_case')
        self.assertEqual(self.members,before)
    def test_prior_manual_value_is_not_replaced(self):
        self.members[0]['nik_raw']='0000000000000077'
        row=self.outcome()['members'][0]
        self.assertEqual((row['status'],row['effective_nik']),('source_conflict',None))
    def test_already_applied_and_leading_zero(self):
        self.members[0]['nik_raw']=self.value
        self.assertEqual(self.outcome()['members'][0]['effective_nik'],self.value)
    def test_source_or_identity_disagreement(self):
        for change in [dict(job='other'),dict(source_sha256='9'*64),dict(member_name='Test One'),dict(row=1)]:
            with self.subTest(change=change):
                c=dict(self.case,**change);rows=self.outcome(cases=[c])['members']
                self.assertFalse(any(x['status']=='corrected_by_reviewer' for x in rows))
                self.assertTrue(all(x['status']=='source_conflict' and x['effective_nik'] is None for x in rows))
    def test_damaged_or_incomplete_routing(self):
        for members,cases,total,count in [
            (self.members,[self.case],None,None),(self.members,[self.case],3,1),
            (self.members,[self.case],2,2),(self.members,[self.case,self.case],2,2),
            ([self.members[0],self.members[0]],[self.case],2,1),
            (self.members,[dict(self.case,row=5)],2,1)]:
            result=self.outcome(members,cases,total,count)
            self.assertFalse(result['routing_complete'])
            self.assertTrue(all(row['effective_nik'] is None for row in result['members']))
    def test_no_decision_or_unclear_has_no_effective_value(self):
        for decision,status in [(None,'awaiting_review'),(dict(action='unreadable',value=None),'needs_clearer_photo')]:
            row=self.outcome(cases=[dict(self.case,decision=decision)])['members'][0]
            self.assertEqual((row['status'],row['effective_nik']),(status,None))
    def test_legacy_format_and_invalid_correction(self):
        self.case.update(legacy=True,decision=dict(action='correct',value='000.000000.0001'))
        self.assertEqual(self.outcome()['members'][0]['effective_nik'],'000.000000.0001')
        self.case['legacy']=False
        self.assertEqual(self.outcome()['members'][0]['status'],'source_conflict')
        self.case.update(decision=dict(action='confirm',value=None))
        self.assertEqual(self.outcome()['members'][0]['status'],'confirmed_as_printed')

    def test_indistinguishable_members_hold_other_rows(self):
        self.members[1] = dict(self.members[0], row_number=1)
        result=self.outcome()
        self.assertFalse(result['member_mapping_complete'])
        self.assertTrue(all(x['effective_nik'] is None for x in result['members']))

    def test_no_printed_digits_cannot_be_confirmed(self):
        self.members[0]['nik_raw']=None
        self.case.update(stored=None, decision=dict(action='confirm',value=None))
        first=self.outcome()['members'][0]
        self.assertEqual((first['status'],first['effective_nik']),('source_conflict',None))
