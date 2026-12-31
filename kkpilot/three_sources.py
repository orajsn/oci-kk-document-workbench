"""Three independent checks for an applicant. Authority stays with the source gates."""
from __future__ import annotations
from hashlib import sha256
import json
from nik_router.routing import birth, namekey
from kkpilot.application_matching import identifier_digits
from kkpilot.printed_evidence import number_key, grouped_value

IDENTITY=('nik_raw','full_name','birth_date_raw')
KEYS=IDENTITY+('kk_number_raw','relationship_to_head')
VERSION='cross-1'
ACTIONS = {
    'correct_application': 'Correct date of birth on form',
    'request_photo': 'Request a clearer photo',
    'verify_identity': 'Check supporting identification',
    'return_application': 'Return application for review',
}


def canon(obj):
    return json.dumps(obj,separators=(',',':'),sort_keys=True,ensure_ascii=False)


def fingerprint(obj):
    return sha256(canon(obj).encode('utf-8')).hexdigest()


def normalized(field,value,layout):
    if not isinstance(value,str) or not value.strip() or len(value)>100:
        return None
    if field in ('nik_raw','kk_number_raw'):
        return identifier_digits(field,value,layout)
    if field=='birth_date_raw':
        return birth(value)
    return namekey(value)


def scan_card(views):
    out={}
    for k in IDENTITY:
        pair=views.get(k,[])
        if len(pair)!=2 or not all(.90<=q.get('confidence',0)<=1 for q in pair):
            continue
        first,last=[normalized(k,t.get('text'),'modern') for t in pair]
        if first and first==last:
            out[k]=pair[0]['text'].strip()
    return out


def bound_member(data):
    rows=data['kk']['members'];layout=data['kk']['layout_family']
    if not rows or [m.get('row_number') for m in rows]!=list(range(1,len(rows)+1)):
        return None
    app=data['application']
    name=normalized('full_name',app.get('full_name'),layout)
    nik=normalized('nik_raw',app.get('nik_raw'),layout)
    if not name or not nik:
        return None
    found_name=[r for r in rows if namekey(r.get('full_name'))==name]
    found_id=[r for r in rows if normalized('nik_raw',r.get('nik_raw'),layout)==nik]
    if len(found_name)!=1 or len(found_id)!=1 or found_name[0] is not found_id[0]:
        return None
    return found_name[0]


def evaluate(data,corrected=None):
    """Determine the row from the received application, never from the expected role or a KTP hint."""
    member=bound_member(data)
    n=member['row_number'] if member else None
    gate=data['gates'].get(str(n),{}) if n else {}
    app=dict(data['application'])
    if corrected is not None:
        app['birth_date_raw']=corrected
    ktp=data['ktp']
    layout=data['kk']['layout_family']
    fields=[]
    for key in KEYS:
        raw=(data['kk']['household'] if key=='kk_number_raw' else (member or {})).get(key)
        kk=normalized(key,raw,layout)
        a=normalized(key,app.get(key),layout)
        if key=='kk_number_raw' and layout=='legacy' and gate.get('boxed') is True:
            # Bind to the exact projected header returned by a verified optical strip.
            # A length, a match with the application or a legacy flag alone is insufficient.
            proof=gate.get('verified_header')
            if grouped_value(proof) and raw==proof and number_key(proof):
                kk=number_key(proof)
                a=number_key(app.get(key))
        k=normalized(key,ktp.get(key),'modern') if key in IDENTITY else None
        app_state='missing' if not kk or not a else 'same' if kk==a else 'different'
        card_state='absent' if key not in IDENTITY else 'missing' if not kk or not k else 'same' if kk==k else 'legacy' if (key=='nik_raw' and layout=='legacy' and len(kk)==13) else 'different'
        fields.append(dict(key=key,kk=raw,ktp=ktp.get(key) if key in IDENTITY else None,
                           application=app.get(key),original=data['application'].get(key),
                           application_state=app_state,card_state=card_state))
    valid_card=all(f['card_state']=='same' for f in fields[:3])
    valid_app=all(f['application_state']=='same' for f in fields)
    trustworthy=bool(gate.get('source')==fingerprint(data['kk']) and gate.get('eligible') and gate.get('bound') and gate.get('ordinal') and not gate.get('hold')
                     and gate.get('birth')=='confirmed' and gate.get('photo')=='supported'
                     and gate.get('pattern')=='consistent' and gate.get('next_step')=='ready')
    can_correct=(trustworthy and valid_card and
                 [f['key'] for f in fields if f['application_state']!='same']==['birth_date_raw']
                 and fields[2]['application_state']=='different')
    clear=bool(n and trustworthy and valid_card and valid_app)
    legacy=gate.get('legacy',{}).get('conflicting_digits',[])
    if not member:
        reason = "The name and NIK do not identify one member. Check the selected documents."
    elif gate.get("pattern") == "conflict":
        parts = " and ".join(gate.get("date_parts") or ["date"])
        reason = f"Check the birth {parts} against supporting identification. Keep the printed NIK."
    elif legacy:
        positions = ", ".join(map(str, legacy))
        reason = f"Check the legacy NIK on row {n}, especially positions {positions}."
    elif gate.get("next_step") == "retake":
        reason = "Check the source. If it is unclear, request a photo of the name, NIK and birth date together."
    elif not trustworthy:
        reason = "Check the row number, name and birth date on the family card."
    elif not valid_card:
        reason = "The identity card is incomplete or differs from the family card. Verify the cardholder."
    elif can_correct:
        reason = "The KTP and KK show the same birth date. Check both before correcting the form."
    elif not valid_app:
        reason = "The application differs from the family card. Return the form for review."
    else:
        reason = "All five application fields match the KK. The KTP agrees on the name, NIK and birth date."
    choices=[] if clear else (['correct_application','return_application'] if can_correct else
             ['request_photo','verify_identity'] if gate.get('next_step')=='retake' else
             ['verify_identity','request_photo','return_application'])
    return dict(row=n,checks={'photo':gate.get('photo','unclear'),
          'ktp':'match' if valid_card else 'legacy' if fields[0]['card_state']=='legacy' else
                'incomplete' if any(f['card_state']=='missing' for f in fields) else 'different',
          'application':'match' if valid_app else 'different' if member else 'unbound',
          'consistency':gate.get('pattern','unknown')},fields=fields,
          state=('corrected' if corrected is not None else 'ready') if clear else 'review',
          actions=choices,reason=reason,focus_digits=legacy,
          prefill={f['key']:f['kk'] for f in fields} if clear else None)


def project(data,event=None):
    initial=evaluate(data)
    if event is None:
        return initial
    if event['action'] not in initial['actions'] or event['row']!=initial['row']:
        raise ValueError('Incompatible review')
    if event['action']=='correct_application':
        value=initial['fields'][2]['kk']
        if value!=event.get('new_value'):
            raise ValueError('Review differs from evidence')
        final=evaluate(data,value)
        if final['state']!='corrected':
            raise ValueError('Correction failed validation')
        final["reason"] = "The birth date on the form was corrected. Both document readings are unchanged."
        return final
    return {**initial, "state": "followup", "prefill": None, "actions": [],
            "reason": "Follow-up recorded. No data was forwarded and no message was sent."}
