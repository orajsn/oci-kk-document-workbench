"""Field-quality controls independent of the development identities."""
from copy import deepcopy
import unittest
from kkpilot.photo_quality import action, bind_evidence, refine_flags, apply_action


def cell(agree=True, stable=True, score=.97):
    return dict(signal=dict(source='b'*64,row_offset=.1,ink_h=12,size=[90,23]),
                match=[agree,agree],confidence=[score,score],weakest_digit=[score,score],
                stable=stable,different=not agree,unread=0)


class QualityChecks(unittest.TestCase):
    def setUp(self):
        self.member=dict(row_number=1,full_name='SYNTHETIC',nik_raw='0000000101010001',birth_date_raw='01-01-2001')
        self.doc=dict(members=[self.member],layout_family='modern',household={})
        self.du=dict(name=True,minimum=.95,du_id_count=1,idmatch=True,du_id_quality=.98,dob=[[True,.95]])
        self.cells={k:cell() for k in ('nik','name','dob','ord')}
        self.flag=dict(row=1,row_binding='unverified',structural=False,birth_evidence='confirmed',
                       primary=True,reasons=['no_unique_row_anchor'])
        self.result=dict(status='review',member_row=1,kk_header_evidence='standard',fields=[])

    def evidence(self,protected=False):
        return bind_evidence(self.doc,self.doc,self.doc,1,'b'*64,self.cells,self.du,
                             {'strength':.42},registered=True,protected=protected)

    def check(self,obs,source='b'*64):
        return refine_flags(self.doc,[self.flag],{1:obs},source_hash=source)[0]['primary']

    def test_recover_only_with_independent_witness(self):
        self.assertFalse(self.check(self.evidence()))
        self.du['name']=False
        self.assertTrue(self.check(self.evidence()))

    def test_do_not_release_a_weak_digit_or_ordinal(self):
        self.cells['nik']['weakest_digit'][1]=.70
        self.assertTrue(self.check(self.evidence()))
        self.cells['nik']=cell()
        self.cells['ord']['signal']['row_offset']=.48
        self.assertTrue(self.check(self.evidence()))

    def test_geometry_cannot_overrule_crop_or_date(self):
        self.assertTrue(self.check(self.evidence(True)))
        self.flag['birth_evidence']='conflict'
        self.assertTrue(self.check(self.evidence()))

    def test_different_source_or_reassigned_member(self):
        evidence=self.evidence()
        self.assertTrue(self.check(evidence,'c'*64))
        self.member['nik_raw']='0000000101010009'
        self.assertTrue(self.check(evidence))
        self.cells['nik']['signal']['source']='c'*64
        self.assertIsNone(self.evidence())

    def test_no_clear_when_du_conflicts_or_is_missing(self):
        self.du['dob']=[[False,.99]]
        self.assertTrue(self.check(self.evidence()))
        self.du=None
        self.assertTrue(self.check(self.evidence()))

    def test_wrong_owner_stays_blocked(self):
        self.flag.update(structural=True,row_binding='conflict',reasons=['row_identity_conflict'])
        self.assertTrue(self.check(self.evidence()))

    def test_only_quality_does_not_force_retake(self):
        self.cells['dob']['signal'].update(ink_h=5,size=[42,12])
        self.assertEqual(action(self.result,self.flag,self.evidence(),'modern')[0],'review')

    def test_contradictory_date_blocks_an_existing_ready_decision(self):
        self.cells['dob']=cell(False,False,.8)
        self.result['status']='ready'
        decision=apply_action(self.result,self.flag,self.evidence(),'modern')
        self.assertEqual(decision['status'],'review')
        self.assertEqual(decision['quality_code'],'date_disagreement')

    def test_only_small_and_unreliable_print_requests_new_image(self):
        self.cells['dob']=cell(False,False,.58)
        self.cells['dob']['signal'].update(ink_h=5,size=[43,12])
        self.assertEqual(action(self.result,self.flag,self.evidence(),'modern')[0],'retake')

    def test_clear_data_conflict_requires_operator_not_better_photo(self):
        self.flag['reasons']=['birth_conflict']
        self.assertEqual(action(self.result,self.flag,self.evidence(),'modern')[1],'printed_inconsistency')

    def test_high_confidence_competing_nik_remains_review(self):
        self.cells['nik']=cell(False,True,.99)
        self.assertEqual(action(self.result,self.flag,self.evidence(),'legacy')[1],'nik_disagreement')
