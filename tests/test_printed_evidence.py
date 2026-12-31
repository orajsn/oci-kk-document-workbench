"""Synthetic regressions for reading the boxed registry header and the printed birth date."""
import copy
import unittest
from kkpilot.printed_evidence import (number_key, verified_header, verified_box_read, joined_date,
    check_date_column, supports_birth, bound_header, boxes, strip_cells)
from kkpilot.application_matching import match_application, identifier_digits, header_evidence
from kkpilot.member_outcomes import member_nik_outcomes
from kkpilot.photo_quality import identity_hash
from test_application_matching import fixture


def pair(text):
    return [dict(text=text,confidence=.995,weakest_digit=.98) for _ in range(2)]


class PrintedEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.app,self.doc,self.ocr=fixture()
        self.text='00.00120012/00345/0008'
        self.number=number_key(self.text)
        self.doc['layout_family']='legacy'
        self.doc['household']['kk_number_raw']=self.number
        self.app['kk_number_raw']=self.text
        self.hybrid=copy.deepcopy(self.doc)
        self.hybrid['household']['kk_number_raw']=self.text
        self.grid=[(40+10*n,33,48+10*n,44) for n in range(19)]
        self.source='a'*64
        self.job=dict(id="example",sha256=self.source)
        self.evidence={}
        for n in [1,2]:
            cells={k:dict(signal={'row_offset':.1,'source':self.source},confidence=[.96,.98],
                       weakest_digit=[.96,.94],match=[True,True],stable=True,different=False,unread=0)
                   for k in ('ord','name','nik','dob')}
            self.evidence[n]=dict(bound=True,protected=False,readers_agree=True,identity=identity_hash(self.doc),
                             row=n,source=self.source,cells=cells,boxed_header=self.text,
                             du=dict(du_id_quality=.98,minimum=.96,name=True,du_id_count=1,idmatch=True,
                             column_checked=True,joined_birth='confirmed',separate_numbers=True,dob=[]))
        self.tokens=[dict(text=t,bbox_pixels=[x,91,xx,103],confidence=.98)
                     for t,x,xx in [('12',200,220),('Agustus',222,301),('1994',302,342)]]
        self.parts={'day':pair('12'),'year':pair('1994')}
        self.anchors=[('12 Agustus 1994',.95,(198,90,344,105))]
        self.printed='12-08-1994'

    def project(self,cases=()):
        out=member_nik_outcomes(self.job,self.doc['members'],cases,2,len(cases))
        return match_application(self.app,self.doc,out,self.ocr,focused=self.evidence,source_hash=self.source)

    def confirm(self):
        return verified_header(self.doc,self.doc,self.hybrid,self.number,self.ocr,self.grid)

    def date(self):
        return check_date_column(self.tokens,self.printed,20,0,self.anchors,lambda:self.parts)['joined_birth']

    def test_valid_boxed_value_keeps_original_and_effective(self):
        prior=copy.deepcopy(self.doc)
        self.assertEqual(self.confirm(),self.text)
        result=self.project()
        self.assertEqual(result['status'],'ready')
        header=next(f for f in result['fields'] if f['key']=='kk_number_raw')
        self.assertEqual((header['original'],header['effective']),(self.number,self.text))
        self.assertEqual(self.doc,prior)

    def test_unproven_length_and_bad_separators(self):
        for t in [self.number[1:],self.text.replace('.', '/'),self.text+'0',self.number.replace('0','O')]:
            self.assertIsNone(number_key(t))
        self.assertIsNone(identifier_digits("kk_number_raw",self.number,"legacy"))
        self.assertIsNone(identifier_digits("nik_raw",self.text,"legacy"))
        self.evidence.clear()
        self.assertEqual(self.project()['status'],'review')

    def test_each_digit_change_fails(self):
        for i,v in enumerate(self.number):
            wrong=self.number[:i]+str((int(v)+1)%10)+self.number[i+1:]
            self.app['kk_number_raw']=wrong
            self.assertEqual(self.project()['status'],'review')
            self.assertIsNone(verified_header(self.doc,self.doc,self.hybrid,wrong,self.ocr,self.grid))

    def test_modern_or_incomplete_grid(self):
        self.grid.pop()
        self.assertIsNone(self.confirm())
        self.doc['layout_family']='modern'
        self.assertEqual(self.project()['status'],'review')

    def test_hybrid_may_not_supply_a_competing_number(self):
        self.hybrid['household']['kk_number_raw']=self.text[:-1]+'3'
        self.assertIsNone(self.confirm())

    def test_unlocated_serial_is_not_corroboration(self):
        self.doc['household']['kk_number_raw']=self.text
        self.doc['household']['form_serial']='ZX 000003343'
        self.hybrid['household']['kk_number_raw']='000003343'
        self.assertIsNone(self.confirm())
        self.ocr['rec_texts'].append('ZX 000003343')
        self.ocr['rec_scores'].append(.99)
        self.ocr['rec_polys'].append([[355,4],[487,4],[487,18],[355,18]])
        self.assertEqual(self.confirm(),self.text)

    def test_two_scales_and_strip_must_agree(self):
        rows={'part'+str(i):pair(t) for i,t in enumerate(['00','00120012','00345','0008'])}
        rows['line']=pair(self.number)
        self.assertEqual(verified_box_read(rows),self.number)
        for part in rows:
            bad=copy.deepcopy(rows)
            bad[part][1]['weakest_digit']=.5
            self.assertIsNone(verified_box_read(bad))
            bad[part][1]=dict(rows[part][1],text='9'+rows[part][1]['text'][1:])
            self.assertIsNone(verified_box_read(bad))
        self.assertIsNone(verified_box_read({}))

    def test_competing_labeled_header(self):
        self.ocr['rec_texts'].append("NO KK: 0000000000000032")
        self.ocr['rec_scores'].append(.94)
        self.ocr['rec_polys'].append([[90,3],[330,3],[330,22],[90,22]])
        self.assertIsNone(self.confirm())
        self.doc['household']['kk_number_raw']='0000000000000031'
        self.assertEqual(header_evidence(self.doc,self.ocr),'conflict')

    def test_stale_source_or_wrong_member(self):
        self.assertEqual(bound_header(self.evidence,self.doc,self.source),self.text)
        self.assertIsNone(bound_header(self.evidence,self.doc,'f'*64))
        for key,value in [('row',1),('identity','f'*64),('source','b'*64),('bound',False)]:
            e=self.evidence[2]
            initial=e[key]
            e[key]=value
            self.assertEqual(self.project()['status'],'review')
            e[key]=initial
        self.evidence.pop(1)
        self.assertEqual(self.project()['status'],'review')

    def test_date_column_exact_or_unreadable_day_glyph(self):
        self.assertEqual(self.date(),'confirmed')
        self.anchors[0]=('I2 Agustus 1994',.96,self.anchors[0][2])
        self.assertEqual(self.date(),'confirmed')
        self.parts['year'][1]['text']='1993'
        self.assertNotEqual(self.date(),'confirmed')

    def test_contradictory_digit(self):
        self.anchors[0]=('12 Agustus 1993',.96,self.anchors[0][2])
        self.assertEqual(self.date(),'conflict')
        self.assertEqual(joined_date(self.tokens,'11-08-1994',20,0),'conflict')

    def test_different_column_or_neighboring_row(self):
        saved=self.anchors
        self.anchors=[('12 Agustus 1994',.98,(550,90,690,105))]
        self.assertNotEqual(self.date(),'confirmed')
        self.anchors=saved
        self.tokens[1]['bbox_pixels']=[222,111,301,123]
        self.assertNotEqual(self.date(),'confirmed')

    def test_other_dates_and_weak_word(self):
        self.anchors*=2
        self.assertNotEqual(self.date(),'confirmed')
        self.anchors.pop()
        self.tokens.append(dict(text='1998',confidence=.98,bbox_pixels=[399,92,445,104]))
        self.assertNotEqual(self.date(),'confirmed')
        self.tokens.pop()
        self.tokens[-1]['confidence']=.50
        self.assertNotEqual(self.date(),'confirmed')

    def test_dob_requires_numeric_check_and_strong_ordinal(self):
        ev=self.evidence[2]
        self.assertTrue(supports_birth(ev))
        ev['cells']['dob']['weakest_digit']=[.8,.85]
        ev['du']['separate_numbers']=False
        self.assertFalse(supports_birth(ev))
        ev['du']['separate_numbers']=True
        self.assertTrue(supports_birth(ev))
        ev['cells']['ord']['weakest_digit'][0]=.5
        self.assertFalse(supports_birth(ev))

    def test_missing_cell_or_unreadable_cell(self):
        cells=self.evidence[2]['cells']
        for key in ('dob','nik','name'):
            entry=cells.pop(key)
            self.assertEqual(self.project()['status'],'review')
            cells[key]=dict(entry,unread=2)
            self.assertEqual(self.project()['status'],'review')
            cells[key]=entry

    def test_operator_confirmation_does_not_drop_independent_dob_conflict(self):
        person=self.doc['members'][1]
        case=dict(job='example',stored=person['nik_raw'],member_name=person['full_name'],
                  source_sha256=self.source,row=2,decision={'action':'confirm'},revision=1)
        self.assertEqual(self.project([case])['status'],'ready')
        self.evidence[2]['du']['joined_birth']='conflict'
        self.assertEqual(self.project([case])['status'],'review')
