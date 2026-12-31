"""Application matching and source checks are independent of the release decision."""
import unittest
from copy import deepcopy
from unittest.mock import patch
from kkpilot.applicant_checks import consistency, comparison, describe
from kkpilot.application_matching import match_application
from kkpilot.member_outcomes import member_nik_outcomes
from kkpilot.legacy_cells import compact_date, legacy_observations
from test_application_matching import fixture


class ApplicantCheckTests(unittest.TestCase):
    def setUp(self):
        self.app,self.doc,self.ocr=fixture()
        self.job={'id':'sample','sha256':'c'*64}

    def result(self):
        state=member_nik_outcomes(self.job,self.doc['members'],[],2,0)
        return match_application(self.app,self.doc,state,self.ocr)

    def test_valid_but_unrelated_application(self):
        previous=self.result()
        self.assertEqual(previous['status'],'ready')
        self.app['relationship_to_head']='LAINNYA'
        data=self.result()
        self.assertEqual(data['status'],'review')
        self.assertEqual(data['checks'],dict(extraction='supported',application='different',consistency='consistent'))

    def test_missing_application_does_not_claim_match(self):
        self.app['kk_number_raw']=None
        data=self.result()
        self.assertEqual(data['checks']['application'],'incomplete')
        self.assertEqual(data['status'],'review')

    def test_two_identical_misreads_are_not_two_confirmations(self):
        self.ocr['rec_texts'][-1]='03-02-1995'
        data=self.result()
        self.assertEqual(data['checks'],dict(extraction='conflict',application='match',consistency='consistent'))
        self.assertEqual(data['status'],'review')

    def test_legible_dob_discrepancy_is_still_held(self):
        self.app['birth_date_raw']=self.doc['members'][1]['birth_date_raw']=self.ocr['rec_texts'][-1]='12-09-1995'
        data=self.result()
        self.assertEqual(data['checks'],dict(extraction='supported',application='match',consistency='conflict'))
        self.assertEqual(data['date_parts'],['month','year'])
        self.assertEqual(data['status'],'review')
        self.assertEqual(self.doc['members'][1]['nik_raw'],'0000001208940202')

    def test_missing_ordinal_is_not_proof(self):
        self.ocr['rec_texts'][4]='?'
        data=self.result()
        self.assertNotEqual(data['checks']['extraction'],'supported')
        self.assertEqual(data['status'],'review')

    def test_operator_correction_is_compared_to_effective_value(self):
        fields=[dict(state='match',input_state='match') for _ in range(5)]
        fields[1].update(state='pending')
        self.assertEqual(comparison(fields),'match')
        fields[1].update(state='different')
        self.assertEqual(comparison(fields),'different')
        fields[1].update(state='match',input_state='different')
        self.assertEqual(comparison(fields),'match')

    def test_pending_case_blocks_without_proof(self):
        row=self.doc['members'][1]
        case=dict(job=self.job['id'],source_sha256=self.job['sha256'],row=2,member_name=row['full_name'],
                  stored=row['nik_raw'],decision=None,revision=0)
        state=member_nik_outcomes(self.job,self.doc['members'],[case],2,1)
        result=match_application(self.app,self.doc,state,self.ocr)
        self.assertEqual(result['checks']['application'],'match')
        self.assertNotEqual(result['checks']['extraction'],'supported')
        self.assertEqual(result['status'],'review')

    def test_legacy_id_does_not_encode_a_modern_date(self):
        f=[dict(key='nik_raw',state='pending',original='000.010101.0000')]
        flag=dict(reasons=['legacy_print_check'])
        self.assertEqual(consistency(self.doc['members'][1],flag,f,'legacy'),('legacy',[]))
        self.assertEqual(consistency(self.doc['members'][1],flag,f,'modern')[0],'invalid')

    def test_female_code_is_preserved(self):
        f=[dict(key='nik_raw',state='match',effective='0000005208940202')]
        m=dict(self.doc['members'][1],sex='P')
        self.assertEqual(consistency(m,dict(reasons=[]),f,'modern'),('consistent',[]))

    def test_compact_date_requires_valid_date(self):
        self.assertIsNotNone(compact_date('12AGU1994'))
        self.assertIsNone(compact_date('31FEB1994'))
        self.assertIsNone(compact_date('I2AGU1994'))

    def test_legacy_is_not_a_license_to_edit(self):
        def pair(t):
            return [dict(text=t,confidence=.97) for _ in (1,3)]
        doc=dict(layout_family='legacy', members=[dict(row_number=1,full_name='NAMA UJI',
                 nik_raw='000.000000.0001',birth_date_raw='12-08-1994')])
        baseline=deepcopy(doc)
        meta=[dict(number='000.000000.0001',name='NAMA UJI',date='12AGU1994',date_score=.98)]
        cells={k:pair(t) for k,t in [('1_ord','1'),('1_name','NAMA UJI'),('1_nik','000.010000.0001'),
               ('1_left','000.010000.'),('1_right','010000.0001'),('1_dob','12AGU1994')]}
        with patch('kkpilot.legacy_cells.legacy_tiles',return_value=(cells,meta,{})):
            check=lambda:legacy_observations(None,{},doc,lambda t:t)[1]
            self.assertEqual(check()['conflicting_digits'],[5])
            cells['1_ord']=pair('2')
            self.assertEqual(check()['conflicting_digits'],[])
            cells['1_ord']=pair('1')
            cells['1_right'][0]['text']='000000.0001'
            self.assertEqual(check()['conflicting_digits'],[])
        self.assertEqual(baseline,doc)
