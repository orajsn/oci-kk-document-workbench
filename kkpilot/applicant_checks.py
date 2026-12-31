"""Keep source evidence, input agreement and structural checks separate from final clearance."""
from nik_router.routing import birth, digits


LABELS = {
    'extraction': {'supported':'Image supports reading', 'unclear':'Unclear', 'conflict':'Readings differ',
                   'reviewed':'Reviewed', 'pending':'Not checked'},
    'application': {'match':'Match', 'different':'Different', 'incomplete':'Incomplete'},
    'consistency': {'consistent':'Consistent', 'conflict':'Date conflict', 'invalid':'Invalid NIK',
                    'legacy':'Legacy format', 'unknown':'Not assessed'},
}


def comparison(fields):
    # A pending NIK can agree with the application before a reviewer sees the photograph.
    # After a correction use the reviewed value. Preserve the original input_state for audit.
    states=[f['input_state'] if f['state']=='pending' else f['state'] for f in fields]
    if 'different' in states:
        return 'different'
    return 'match' if len(states)==5 and all(s=='match' for s in states) else 'incomplete'


def consistency(member, flag, fields, layout):
    if not member or not flag:
        return 'unknown', []
    number=next((f for f in fields if f['key']=='nik_raw'),{})
    val=number.get('original') if number.get('state')=='pending' else number.get('effective')
    nik=digits(val,allow_legacy=layout=='legacy')
    if not nik or 'invalid_format' in flag['reasons'] or 'duplicate' in flag['reasons']:
        return 'invalid',[]
    if layout=='legacy' and len(nik)==13:
        return 'legacy',[]
    birthday=birth(member.get('birth_date_raw'))
    if len(nik)!=16 or not birthday:
        return 'unknown',[]
    sex=(member.get('sex') or '').strip().upper()
    allowed={birthday.day,birthday.day+40}
    if sex in ('L','LAKI-LAKI','LAKI LAKI'):
        allowed={birthday.day}
    elif sex in ('P','PEREMPUAN'):
        allowed={birthday.day+40}
    conflicts=[]
    if int(nik[6:8]) not in allowed:
        conflicts.append('day')
    if int(nik[8:10])!=birthday.month:
        conflicts.append('month')
    if int(nik[10:12])!=birthday.year%100:
        conflicts.append('year')
    if conflicts or 'birth_conflict' in flag['reasons']:
        return 'conflict',conflicts
    return 'consistent',[]


def source_support(result,flag,proof,review):
    if not flag or not result.get('member_row') or result['status']=='checking':
        return 'pending'
    confirmed=review.get('status') in ('confirmed_as_printed','corrected_by_reviewer')
    cells=proof.get('cells') or {}
    legacy=proof.get('legacy_checks') or {}
    row=result['member_row']
    if (result['applicant_birth_evidence']=='conflict' or result['kk_header_evidence']=='conflict'
            or flag['row_binding']=='conflict' or (not confirmed and legacy.get('conflicting_digits'))):
        return 'conflict'
    if (flag['row_binding']!='confirmed' or flag.get('printed_ordinal')!=row
            or result['applicant_birth_evidence']!='confirmed'
            or result['kk_header_evidence'] not in ('standard','confirmed')):
        return 'unclear'
    for k in ('name','dob','nik'):
        if confirmed and k=='nik':
            continue
        cell=cells.get(k)
        if cell and cell.get('different'):
            return 'conflict'
        if proof and (not cell or cell.get('unread')==2):
            return 'unclear'
    if review.get('status')=='needs_clearer_photo':
        return 'unclear'
    if confirmed:
        return 'reviewed'
    if review.get('status')=='awaiting_review':
        # An internal date inconsistency is a different question from legibility.
        du=proof.get('du') or {}
        dates=du.get('dob') or []
        if not (set(flag['reasons'])=={'birth_conflict'} and proof.get('readers_agree')
                and du.get('idmatch') and du.get('du_id_count')==1 and du.get('du_id_quality',0)>=.90
                and du.get('name') and du.get('minimum',0)>=.90
                and len(dates)==1 and dates[0][0] and dates[0][1]>=.90):
            return 'unclear'
        for k in ('ord','name','nik','dob'):
            cell=cells.get(k) or {}
            if (cell.get('match')!=[True,True] or not cell.get('stable')
                    or not 0 <= (cell.get('signal') or {}).get('row_offset',1) <= .35
                    or len(cell.get('confidence',[]))!=2 or min(cell['confidence'])<.90):
                return 'unclear'
    return 'supported'


def describe(result, flag, evidence, member, review, layout):
    proof=evidence or {}
    photo=source_support(result,flag,proof,review)
    evaluation,issues=consistency(member,flag,result['fields'],layout)
    raw=comparison(result['fields'])
    result['checks']={'extraction':photo,'application':raw,'consistency':evaluation}
    result['check_labels']={k:LABELS[k][v] for k,v in result['checks'].items()}
    result['date_parts']=issues
    legacy=proof.get('legacy_checks') or {}
    result['legacy_checks']=legacy
    points=legacy.get('conflicting_digits',[])
    if result['status']=='review' and photo=='supported' and issues and raw=='match':
        parts=' and '.join(issues)
        result['reason']=f"Check the birth {parts} in a supporting document. Keep the printed digits."
    if points and review.get('status') not in ('confirmed_as_printed','corrected_by_reviewer'):
        if result['status']=='ready':
            result.update(status='review',next_step='review',quality_code='nik_disagreement',focus_fields=['nik'])
        if result['status']=='review' and result['next_step']=='review':
            positions = ", ".join(map(str, points))
            result["reason"] = f"Check row {result['member_row']}, especially NIK positions {positions}."
    return result
