"""Read narrow legacy tables by the printed column borders and shared row slope."""
from __future__ import annotations

import re
import statistics
from nik_router.routing import box, birth, digits, namekey

COMPACT = re.compile(r'([0-9]{1,2})[ .-]*([a-zA-Z]{3,9})[ .-]*([0-9]{4})')


def compact_date(text):
    if not isinstance(text, str):
        return None
    parsed = COMPACT.fullmatch(text.strip())
    return birth(' '.join(parsed.groups())) if parsed else birth(text)


def legacy_tiles(image, page, count):
    """Require a complete ID column and a full date-shaped column before placing the row crops."""
    import cv2
    import numpy as np
    from PIL import Image
    if count < 2:
        return None
    tokens = [(s,conf,b) for s,conf,poly in zip(page['rec_texts'],page['rec_scores'],page['rec_polys'])
              if (b:=box(poly)) and isinstance(s,str)]
    center=lambda b:((b[0]+b[2])/2,(b[1]+b[3])/2)
    ids=sorted([(s,sc,b) for s,sc,b in tokens if len(digits(s,allow_legacy=True) or '')==13 and sc>=.90],
               key=lambda k:center(k[2])[1])
    if len(ids)!=count:
        return None
    pitch=statistics.median(center(b[2])[1]-center(a[2])[1] for a,b in zip(ids,ids[1:]))
    if pitch<9 or max(center(v[2])[0] for v in ids)-min(center(v[2])[0] for v in ids)>.65*pitch:
        return None
    dates=sorted([(s,sc,b) for s,sc,b in tokens if b[0]>ids[0][2][2] and COMPACT.fullmatch(s.strip())
                  and abs(center(b)[1]-center(ids[0][2])[1])<(count+.5)*pitch],
                 key=lambda k:center(k[2])[1])
    if len(dates)!=count:
        return None
    slopes=[(center(d[2])[1]-center(i[2])[1])/(center(d[2])[0]-center(i[2])[0]) for d,i in zip(dates,ids)]
    slope=statistics.median(slopes)
    if abs(slope)>.12:
        return None
    level=lambda b:center(b)[1]-center(b)[0]*slope
    levels=[level(i[2]) for i in ids]
    if (any(abs(a-level(d[2]))>.24*pitch for a,d in zip(levels,dates))
        or any(abs(b-a-pitch)>.22*pitch for a,b in zip(levels,levels[1:]))):
        return None
    first=round(min(levels[0],center(ids[0][2])[1])-pitch*2.4)
    last=round(max(levels[-1],center(ids[-1][2])[1])+pitch*2.4)
    if first<0 or last>=image.height:
        return None
    gray=np.asarray(image.convert("L"))
    ink=cv2.adaptiveThreshold(gray,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,31,7)
    vertical=cv2.morphologyEx(ink[first:last],cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT,(1,round(2.4*pitch))))
    borders=sorted(x+w/2 for x,y,w,h in map(cv2.boundingRect,cv2.findContours(
        vertical,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0])
        if h>=2.5*pitch and w<.45*pitch)
    before=[x for x in borders if x<min(i[2][0] for i in ids)]
    if len(before)<3 or not pitch<=before[-2]-before[-3]<=3.5*pitch:
        return None
    order_left,order_right,name_right=before[-3:]
    if name_right-order_right < 4*pitch:
        return None
    fields={};meta=[]
    for n,(i,d,y) in enumerate(zip(ids,dates,levels),1):
        def band(left,right):
            left=round(left); right=round(right)
            height=round(.94*pitch)
            return image.transform((right-left,height),Image.Transform.AFFINE,
                (1,0,left,slope,1,y+left*slope-height/2),resample=Image.Resampling.BICUBIC,fillcolor='white')
        names=[t for t in tokens if t[2][0]>=order_right and t[2][2]<name_right
               and abs(level(t[2])-y)<.34*pitch and re.search('[a-zA-Z]',t[0])]
        row={'ord':band(order_left+2,order_right-2),'nik':band(i[2][0]-2,i[2][2]+2),
             'dob':band(d[2][0]-2,d[2][2]+2)}
        if len(names)==1:
            row['name']=band(names[0][2][0]-2,names[0][2][2]+2)
        # Split only near visible group boundaries, with overlaps covering all 13 digits.
        if re.fullmatch(r'\d{3}\.\d{6}\.\d{4}',i[0]):
            raw=np.asarray(row['nik'].convert('L'))
            counts=(raw < np.percentile(raw,80)-max(12,(np.percentile(raw,95)-np.percentile(raw,5))*.45)).sum(0)
            w=len(counts)
            def valley(at):
                return min(range(round(w*(at-.03)),round(w*(at+.03))+1),key=lambda x:(counts[x],abs(x-w*at)))
            row['left']=row['nik'].crop((0,0,valley(.70),row['nik'].height))
            row['right']=row['nik'].crop((valley(.24),0,w,row['nik'].height))
        fields.update({str(n)+'_'+k:v for k,v in row.items()})
        meta.append({'name':names[0][0] if len(names)==1 else None,'number':i[0],'date':d[0],
                     'date_score':float(d[1]),'number_score':float(i[1])})
    return fields,meta,dict(slope=round(slope,5),pitch=round(pitch,2),ordinal=[order_left,order_right])



def legacy_observations(image, page, document, scan):
    """Return diagnostics only. A disagreement cannot replace a digit or dismiss an open case."""
    if document.get('layout_family')!='legacy':
        return {}
    people=document.get('members') or []
    if [m.get('row_number') for m in people]!=list(range(1,len(people)+1)):
        return {}
    cells=legacy_tiles(image,page,len(people))
    if not cells:
        return {}
    tiles,meta,geometry=cells
    reads=scan(tiles)
    if not reads or set(tiles)!=set(reads):
        return {}
    result={}
    for n,(member,anchor) in enumerate(zip(people,meta),1):
        target=digits(member.get('nik_raw'),allow_legacy=True)
        expected=birth(member.get('birth_date_raw'))
        if not target or len(target)!=13 or not expected:
            continue
        def pair(label, normal):
            views=reads.get(f'{n}_{label}',[])
            if len(views)!=2 or not all(.88 <= w.get('confidence',0) <= 1 for w in views):
                return None
            a,b=[normal(w.get('text','')) for w in views]
            return a if a and a==b else None
        def seq(text):
            return re.sub(r'[ .]','',text) if re.fullmatch(r'[0-9]+(?:[ .]+[0-9]+)*',text.strip()) else None
        ordinal=pair('ord',lambda t:t.strip(' .)'))==str(n)
        name=namekey(member.get('full_name'))
        named=bool(name and namekey(anchor['name'])==pair('name',namekey)==name)
        date=bool(anchor['date_score']>=.90 and compact_date(anchor['date'])==pair('dob',compact_date)==expected)
        full=pair('nik',seq)
        # The prefix crop ends at the second dot. Only its outermost separator can be clipped.
        def prefix(text):
            return seq(text.removesuffix('.')) if re.fullmatch(r'[0-9]{3}\.[0-9]{6}\.?',text) else None
        left,right=pair('left',prefix),pair('right',seq)
        consistent=bool(full and len(full)==13 and full[:9]==left and full[3:]==right)
        overlap=bool(ordinal and named and consistent and digits(anchor['number'],allow_legacy=True)==target)
        positions=[k for k,(x,y) in enumerate(zip(full,target),1) if x!=y] if overlap else []
        result[n]=dict(ordinal=ordinal,name_agrees=named,date_agrees=date,
                       groups_agree=consistent,conflicting_digits=positions,
                       row_located=bool(ordinal and named and date))
    return result
